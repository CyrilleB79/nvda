# A part of NonVisual Desktop Access (NVDA)
# Copyright (C) 2012-2026 NV Access Limited, Leonard de Ruijter, Cyrille Bougot
# This file is covered by the GNU General Public License.
# See the file COPYING for more details.

import os  # noqa: I001
from typing import Any

import comtypes
from comtypes.automation import IDispatch
from dataclasses import dataclass, field
import comtypes.client
import ctypes

import comtypes.client.lazybind
import config
import oleacc
import comHelper
import ui
import colors
import api
import speech
from speech import sayAll
import winUser
import msoAutoShapeTypes
from NVDAObjects import NVDAObjectTextInfo
from displayModel import DisplayModelTextInfo, EditableTextDisplayModelTextInfo
import textInfos
import textInfos.offsets
import eventHandler
import appModuleHandler
from NVDAObjects.IAccessible import IAccessible
from NVDAObjects.window import Window
from NVDAObjects.behaviors import EditableTextWithoutAutoSelectDetection, EditableText
import braille
from browseMode import BrowseModeDocumentTreeInterceptor, TextInfoQuickNavItem, ElementsListDialog
import controlTypes
from controlTypes import TextPosition
from logHandler import log
import scriptHandler
from locationHelper import RectLTRB, RectLTWH
from NVDAObjects.window._msOfficeChart import OfficeChart
from utils.urlUtils import _LinkData

# Translators: The name of a category of NVDA commands.
SCRCAT_POWERPOINT = _("PowerPoint")

# Window classes where PowerPoint's object model should be used
# These also all request to have their (incomplete) UI Automation implementations  disabled. [MS Office 2013]
objectModelWindowClasses = set(["paneClassDC", "mdiClass", "screenClass"])  # noqa: C405

MATHTYPE_PROGID = "Equation.DSMT"


# comtypes COM interface definition for Powerpoint application object's events
class EApplication(IDispatch):
	_iid_ = comtypes.GUID("{914934C2-5A91-11CF-8700-00AA0060263B}")
	_methods_ = []  # noqa: RUF012
	_disp_methods_ = [  # noqa: RUF012
		comtypes.DISPMETHOD(
			[comtypes.dispid(2001)],
			None,
			"WindowSelectionChange",
			(["in"], ctypes.POINTER(IDispatch), "sel"),
		),
		comtypes.DISPMETHOD(
			[comtypes.dispid(2013)],
			None,
			"SlideShowNextSlide",
			(["in"], ctypes.POINTER(IDispatch), "slideShowWindow"),
		),
	]


# Our implementation of the EApplication COM interface to receive application events
class ppEApplicationSink(comtypes.COMObject):
	_com_interfaces_ = [EApplication, IDispatch]  # noqa: RUF012

	def SlideShowNextSlide(self, slideShowWindow=None):
		i = winUser.getGUIThreadInfo(0)
		oldFocus = api.getFocusObject()
		if not isinstance(oldFocus, SlideShowWindow) or i.hwndFocus != oldFocus.windowHandle:
			return
		oldFocus.treeInterceptor.rootNVDAObject.handleSlideChange()

	def WindowSelectionChange(self, sel):
		i = winUser.getGUIThreadInfo(0)
		oldFocus = api.getFocusObject()
		if not isinstance(oldFocus, Window) or i.hwndFocus != oldFocus.windowHandle:
			return
		if isinstance(oldFocus, DocumentWindow):
			documentWindow = oldFocus
		elif isinstance(oldFocus, PpObject):
			documentWindow = oldFocus.documentWindow
		else:
			return
		documentWindow.ppSelection = sel
		documentWindow.handleSelectionChange()


# Bullet types
ppBulletNumbered = 2

# media types
ppVideo = 3
ppAudio = 2

# values for enumeration 'PpPlaceholderType'
ppPlaceholderMixed = -2
ppPlaceholderTitle = 1
ppPlaceholderBody = 2
ppPlaceholderCenterTitle = 3
ppPlaceholderSubtitle = 4
ppPlaceholderVerticalTitle = 5
ppPlaceholderVerticalBody = 6
ppPlaceholderObject = 7
ppPlaceholderChart = 8
ppPlaceholderBitmap = 9
ppPlaceholderMediaClip = 10
ppPlaceholderOrgChart = 11
ppPlaceholderTable = 12
ppPlaceholderSlideNumber = 13
ppPlaceholderHeader = 14
ppPlaceholderFooter = 15
ppPlaceholderDate = 16
ppPlaceholderVerticalObject = 17
ppPlaceholderPicture = 18

ppPlaceholderLabels = {
	# Translators: Describes a type of placeholder shape in Microsoft PowerPoint.
	ppPlaceholderTitle: _("Title placeholder"),
	# Translators: Describes a type of placeholder shape in Microsoft PowerPoint.
	ppPlaceholderBody: _("Text placeholder"),
	# Translators: Describes a type of placeholder shape in Microsoft PowerPoint.
	ppPlaceholderCenterTitle: _("Center Title placeholder"),
	# Translators: Describes a type of placeholder shape in Microsoft PowerPoint.
	ppPlaceholderSubtitle: _("Subtitle placeholder"),
	# Translators: Describes a type of placeholder shape in Microsoft PowerPoint.
	ppPlaceholderVerticalTitle: _("Vertical Title placeholder"),
	# Translators: Describes a type of placeholder shape in Microsoft PowerPoint.
	ppPlaceholderVerticalBody: _("Vertical Text placeholder"),
	# Translators: Describes a type of placeholder shape in Microsoft PowerPoint.
	ppPlaceholderObject: _("Object placeholder"),
	# Translators: Describes a type of placeholder shape in Microsoft PowerPoint.
	ppPlaceholderChart: _("Chart placeholder"),
	# Translators: Describes a type of placeholder shape in Microsoft PowerPoint.
	ppPlaceholderBitmap: _("Bitmap placeholder"),
	# Translators: Describes a type of placeholder shape in Microsoft PowerPoint.
	ppPlaceholderMediaClip: _("Media Clip placeholder"),
	# Translators: Describes a type of placeholder shape in Microsoft PowerPoint.
	ppPlaceholderOrgChart: _("Org Chart placeholder"),
	# Translators: Describes a type of placeholder shape in Microsoft PowerPoint.
	ppPlaceholderTable: _("Table placeholder"),
	# Translators: Describes a type of placeholder shape in Microsoft PowerPoint.
	ppPlaceholderSlideNumber: _("Slide Number placeholder"),
	# Translators: Describes a type of placeholder shape in Microsoft PowerPoint.
	ppPlaceholderHeader: _("Header placeholder"),
	# Translators: Describes a type of placeholder shape in Microsoft PowerPoint.
	ppPlaceholderFooter: _("Footer placeholder"),
	# Translators: Describes a type of placeholder shape in Microsoft PowerPoint.
	ppPlaceholderDate: _("Date placeholder"),
	# Translators: Describes a type of placeholder shape in Microsoft PowerPoint.
	ppPlaceholderVerticalObject: _("Vertical Object placeholder"),
	# Translators: Describes a type of placeholder shape in Microsoft PowerPoint.
	ppPlaceholderPicture: _("Picture placeholder"),
}

# selection types
ppSelectionNone = 0
ppSelectionSlides = 1
ppSelectionShapes = 2
ppSelectionText = 3

# values for enumeration 'PpViewType'
ppViewSlide = 1
ppViewSlideMaster = 2
ppViewNotesPage = 3
ppViewHandoutMaster = 4
ppViewNotesMaster = 5
ppViewOutline = 6
ppViewSlideSorter = 7
ppViewTitleMaster = 8
ppViewNormal = 9
ppViewPrintPreview = 10
ppViewThumbnails = 11
ppViewMasterThumbnails = 12

ppViewTypeLabels = {
	# Translators: a label for a particular view or pane in Microsoft PowerPoint
	ppViewSlide: _("Slide view"),
	# Translators: a label for a particular view or pane in Microsoft PowerPoint
	ppViewSlideMaster: _("Slide Master view"),
	# Translators: a label for a particular view or pane in Microsoft PowerPoint
	ppViewNotesPage: _("Notes page"),
	# Translators: a label for a particular view or pane in Microsoft PowerPoint
	ppViewHandoutMaster: _("Handout Master view"),
	# Translators: a label for a particular view or pane in Microsoft PowerPoint
	ppViewNotesMaster: _("Notes Master view"),
	# Translators: a label for a particular view or pane in Microsoft PowerPoint
	ppViewOutline: _("Outline view"),
	# Translators: a label for a particular view or pane in Microsoft PowerPoint
	ppViewSlideSorter: _("Slide Sorter view"),
	# Translators: a label for a particular view or pane in Microsoft PowerPoint
	ppViewTitleMaster: _("Title Master view"),
	# Translators: a label for a particular view or pane in Microsoft PowerPoint
	ppViewNormal: _("Normal view"),
	# Translators: a label for a particular view or pane in Microsoft PowerPoint
	ppViewPrintPreview: _("Print Preview"),
	# Translators: a label for a particular view or pane in Microsoft PowerPoint
	ppViewThumbnails: _("Thumbnails"),
	# Translators: a label for a particular view or pane in Microsoft PowerPoint
	ppViewMasterThumbnails: _("Master Thumbnails"),
}

# values for enumeration 'MsoShapeType'
msoShapeTypeMixed = -2
msoAutoShape = 1
msoCallout = 2
msoChart = 3
msoComment = 4
msoFreeform = 5
msoGroup = 6
msoEmbeddedOLEObject = 7
msoFormControl = 8
msoLine = 9
msoLinkedOLEObject = 10
msoLinkedPicture = 11
msoOLEControlObject = 12
msoPicture = 13
msoPlaceholder = 14
msoTextEffect = 15
msoMedia = 16
msoTextBox = 17
msoScriptAnchor = 18
msoTable = 19
msoCanvas = 20
msoDiagram = 21
msoInk = 22
msoInkComment = 23
msoSmartArt = 24

msoShapeTypesToNVDARoles = {
	msoChart: controlTypes.Role.CHART,
	msoGroup: controlTypes.Role.GROUPING,
	msoEmbeddedOLEObject: controlTypes.Role.EMBEDDEDOBJECT,
	msoLine: controlTypes.Role.LINE,
	msoLinkedOLEObject: controlTypes.Role.EMBEDDEDOBJECT,
	msoLinkedPicture: controlTypes.Role.GRAPHIC,
	msoPicture: controlTypes.Role.GRAPHIC,
	msoTextBox: controlTypes.Role.TEXTFRAME,
	msoTable: controlTypes.Role.TABLE,
	msoCanvas: controlTypes.Role.CANVAS,
	msoDiagram: controlTypes.Role.DIAGRAM,
	msoSmartArt: controlTypes.Role.DIAGRAM,
}


# PpMouseActivation
ppMouseClick = 1

# PpActionType
ppActionHyperlink = 7


def getBulletText(ppBulletFormat):
	t = ppBulletFormat.type
	if t == ppBulletNumbered:
		return (
			"%d." % ppBulletFormat.number  # noqa: UP031
		)  # (ppBulletFormat.startValue+(ppBulletFormat.number-1))
	elif t:
		return chr(ppBulletFormat.character)


def walkPpShapeRange(ppShapeRange):
	for ppShape in ppShapeRange:
		if ppShape.type == msoGroup:
			for ppChildShape in walkPpShapeRange(ppShape.groupItems):  # noqa: UP028
				yield ppChildShape
		else:
			yield ppShape


class PaneClassDC(Window):
	"""Handles fetching of the Powerpoint object model."""

	presentationType = Window.presType_content
	role = controlTypes.Role.PANE
	value = None
	TextInfo = DisplayModelTextInfo

	_cache_currentSlide = False

	def _get_currentSlide(self):
		try:
			ppSlide = self.ppObjectModel.view.slide
		except comtypes.COMError:
			return None
		self.currentSlide = SlideBase(windowHandle=self.windowHandle, documentWindow=self, ppObject=ppSlide)
		return self.currentSlide

	def _get_ppVersionMajor(self):
		self.ppVersionMajor = int(self.ppObjectModel.application.version.split(".")[0])
		return self.ppVersionMajor


class DocumentWindow(PaneClassDC):
	"""Represents the document window for a presentation. Bounces focus to the currently selected slide, shape or text frame."""

	def _get_ppDocumentViewType(self):
		try:
			viewType = self.ppObjectModel.viewType
		except comtypes.COMError:
			return None
		self.ppDocumentViewType = viewType
		return self.ppDocumentViewType

	def _get_ppActivePaneViewType(self):
		try:
			viewType = self.ppObjectModel.activePane.viewType
		except comtypes.COMError:
			return None
		self.ppActivePaneViewType = viewType
		return self.ppActivePaneViewType

	def _isEqual(self, other):
		return self.windowHandle == other.windowHandle and self.name == other.name

	def _get_name(self):
		label = ppViewTypeLabels.get(self.ppActivePaneViewType)
		if not label:
			return super(PaneClassDC, self).name
		slide = self.currentSlide
		if slide:
			label = " - ".join([slide.name, label])  # noqa: FLY002
		return label

	def _get_currentSlide(self):
		if self.ppActivePaneViewType in (ppViewSlideSorter, ppViewThumbnails, ppViewMasterThumbnails):
			return None
		return super().currentSlide

	def _get_ppSelection(self):
		"""Fetches and caches the current Powerpoint Selection object for the current presentation."""
		self.ppSelection = self.ppObjectModel.selection
		return self.ppSelection

	def _get_selection(self):
		"""Fetches an NVDAObject representing the current presentation's selected slide, shape or text frame."""
		sel = self.ppSelection
		selType = sel.type
		# MS Powerpoint 2007 and below does not correctly indecate text selection in the notes page when in normal view
		if selType == 0 and self.ppVersionMajor <= 12:  # noqa: SIM102
			if self.ppActivePaneViewType == ppViewNotesPage and self.ppDocumentViewType == ppViewNormal:
				selType = ppSelectionText
		if selType == ppSelectionShapes:  # Shape
			# The selected shape could be within a group shape
			if sel.hasChildShapeRange:
				ppObj = sel.childShapeRange[1]
			else:  # a normal top level shape
				ppObj = sel.shapeRange[1]
			# Specifically handle shapes representing a table as they have row and column counts etc
			if ppObj.hasTable:
				return Table(windowHandle=self.windowHandle, documentWindow=self, ppObject=ppObj)
			elif ppObj.hasChart:
				return ChartShape(windowHandle=self.windowHandle, documentWindow=self, ppObject=ppObj)
			else:  # Generic shape
				return Shape(windowHandle=self.windowHandle, documentWindow=self, ppObject=ppObj)
		elif selType == ppSelectionText:  # Text frame
			# TextRange objects in Powerpoint do not allow moving/expanding.
			# Therefore A full TextRange object must be fetched from the original TextFrame the selection is in.
			# MS Powerpoint 2003 also throws COMErrors when there is no TextRange.parent
			try:
				ppObj = sel.textRange.parent
			except comtypes.COMError:
				ppObj = None
			if ppObj:
				return TextFrame(windowHandle=self.windowHandle, documentWindow=self, ppObject=ppObj)
			# For TextRange objects for TextFrame objects in table cells and the notes page, TextRange object's parent does not work!
			# For tables: Get the shape the selection is in -- should be the table.
			try:
				shape = sel.shapeRange[1]
			except comtypes.COMError:
				shape = None
			if shape and shape.hasTable:
				# Only way to find the selected cell in a table is to... walk through it.
				selectedTableCell = None
				colNum = 0
				for col in shape.table.columns:
					colNum += 1
					rowNum = 0
					for tableCell in col.cells:
						rowNum += 1
						if tableCell.selected:
							selectedTableCell = tableCell
							break
					if selectedTableCell:
						break
				if selectedTableCell:
					# We found the selected table cell
					# The TextFrame we want is within the shape in this table cell.
					# However, the shape in the table cell seems to always be rather broken -- hardly any properties work.
					# Therefore, Explicitly set the table cell as the TextFrame object's parent, skipping the broken shape
					ppObj = selectedTableCell.shape.textFrame
					obj = TableCellTextFrame(
						windowHandle=self.windowHandle,
						documentWindow=self,
						ppObject=ppObj,
					)
					table = Table(windowHandle=self.windowHandle, documentWindow=self, ppObject=shape)
					obj.parent = TableCell(
						windowHandle=self.windowHandle,
						documentWindow=self,
						ppObject=selectedTableCell,
						table=table,
						rowNumber=rowNum,
						columnNumber=colNum,
					)
					return obj
			# TextRange object did not have a parent, and we're not in a table.
			if self.ppActivePaneViewType == ppViewNotesPage and self.ppDocumentViewType == ppViewNormal:
				# We're in the notes page in normal view
				# The TextFrame in this case will be located in the notes page's second shape.
				slide = sel.slideRange[1]
				notesPage = slide.notesPage[1]
				shape = notesPage.shapes[2]
				ppObj = shape.textFrame
				return NotesTextFrame(windowHandle=self.windowHandle, documentWindow=self, ppObject=ppObj)
			if ppObj:
				return TextFrame(windowHandle=self.windowHandle, documentWindow=self, ppObject=ppObj)
		if selType == ppSelectionSlides:
			try:
				ppObj = sel.slideRange[1]
			except comtypes.COMError:
				# Master thumbnails sets the selected slide as view.slide but not selection.slideRange
				try:
					ppObj = self.ppObjectModel.view.slide
				except comtypes.COMError:
					ppObj = None
			if ppObj:
				return SlideBase(windowHandle=self.windowHandle, documentWindow=self, ppObject=ppObj)

	def _get_focusRedirect(self):
		return self.selection

	def _get_firstChild(self):
		return self.selection

	def handleSelectionChange(self):
		"""Pushes focus to the newly selected object."""
		if getattr(self, "_isHandlingSelectionChange", False):
			# #3394: A COM event can cause this function to run within itself.
			# This can cause double speaking, so stop here if we're already running.
			return
		self._isHandlingSelectionChange = True
		try:
			obj = self.selection
			if not obj:
				obj = IAccessible(
					windowHandle=self.windowHandle,
					IAccessibleObject=self.IAccessibleObject,
					IAccessibleChildID=self.IAccessibleChildID,
				)
			if obj and obj != eventHandler.lastQueuedFocusObject:
				eventHandler.queueEvent("gainFocus", obj)
		finally:
			self._isHandlingSelectionChange = False

	def script_selectionChange(self, gesture):
		gesture.send()
		if scriptHandler.isScriptWaiting():
			return
		self.handleSelectionChange()

	script_selectionChange.canPropagate = True

	__gestures = {  # noqa: RUF012
		k: "selectionChange"
		for k in (
			"kb:tab",
			"kb:shift+tab",
			"kb:leftArrow",
			"kb:rightArrow",
			"kb:upArrow",
			"kb:downArrow",
			"kb:shift+leftArrow",
			"kb:shift+rightArrow",
			"kb:shift+upArrow",
			"kb:shift+downArrow",
			"kb:pageUp",
			"kb:pageDown",
			"kb:home",
			"kb:control+home",
			"kb:end",
			"kb:control+end",
			"kb:shift+home",
			"kb:shift+control+home",
			"kb:shift+end",
			"kb:shift+control+end",
			"kb:delete",
			"kb:backspace",
		)
	}


class OutlinePane(EditableTextWithoutAutoSelectDetection, PaneClassDC):
	TextInfo = EditableTextDisplayModelTextInfo
	role = controlTypes.Role.EDITABLETEXT


class PpObject(Window):
	"""
	The base NVDAObject for slides, shapes and text frames.
	Accepts and holds references to the original Document window, and the current object's Powerpoint object.
	Also has some utility functions and scripts for managing selection changes.
	Note No events are used to detect selection changes, its all keyboard commands for now.
	"""

	next = None
	previous = None

	def __init__(self, windowHandle=None, documentWindow=None, ppObject=None):
		self.documentWindow = documentWindow
		self.ppObject = ppObject
		super().__init__(windowHandle=windowHandle)

	def _get_parent(self):
		return self.documentWindow

	def script_selectionChange(self, gesture):
		return self.documentWindow.script_selectionChange(gesture)

	__gestures = {  # noqa: RUF012
		"kb:escape": "selectionChange",
	}


class SlideBase(PpObject):
	presentationType = Window.presType_content

	def findOverlayClasses(self, clsList):
		if isinstance(self.documentWindow, DocumentWindow) and self.documentWindow.ppActivePaneViewType in (
			ppViewSlideMaster,
			ppViewTitleMaster,
			ppViewNotesMaster,
			ppViewHandoutMaster,
			ppViewMasterThumbnails,
		):
			clsList.append(Master)
		else:
			clsList.append(Slide)
		clsList.append(SlideBase)

	def _isEqual(self, other):
		return super()._isEqual(other) and self.name == other.name

	role = controlTypes.Role.PANE


class Slide(SlideBase):
	"""Represents a single slide in Powerpoint."""

	def _get_name(self):
		try:
			title = self.ppObject.shapes.title.textFrame.textRange.text
		except comtypes.COMError:
			title = None
		try:
			number = self.ppObject.slideNumber
		except comtypes.COMError:
			number = ""
		# Translators: the label for a slide in Microsoft PowerPoint.
		name = _("Slide {slideNumber}").format(slideNumber=number)
		if title:
			name += " (%s)" % title  # noqa: UP031
		return name

	def _get_positionInfo(self):
		slideNumber = self.ppObject.slideNumber
		numSlides = self.ppObject.parent.slides.count
		return {"indexInGroup": slideNumber, "similarItemsInGroup": numSlides}


class Master(SlideBase):
	def _get_name(self):
		return self.ppObject.name


class Shape(PpObject):
	"""Represents a single shape (rectangle, group, picture, Text bos etc in Powerpoint."""

	presentationType = Window.presType_content

	def __init__(self, **kwargs):
		super().__init__(**kwargs)
		if self.role == controlTypes.Role.EMBEDDEDOBJECT:  # noqa: SIM102
			if self.ppObject.OLEFormat.ProgID.startswith(MATHTYPE_PROGID):
				self.role = controlTypes.Role.MATH

	def _get__overlapInfo(self):
		left = self.ppObject.left
		top = self.ppObject.top
		right = left + self.ppObject.width
		bottom = top + self.ppObject.height
		name = self.ppObject.name
		slideShapeRange = self.documentWindow.currentSlide.ppObject.shapes.range()
		otherIsBehind = True
		infrontInfo = None
		behindInfo = None
		for ppShape in walkPpShapeRange(slideShapeRange):
			otherName = ppShape.name
			if otherName == name:
				otherIsBehind = False
				continue
			otherLeft = ppShape.left
			otherTop = ppShape.top
			otherRight = otherLeft + ppShape.width
			otherBottom = otherTop + ppShape.height
			if otherLeft >= right or otherRight <= left:
				continue
			if otherTop >= bottom or otherBottom <= top:
				continue
			info = {}
			otherShape = Shape(
				windowHandle=self.windowHandle,
				documentWindow=self.documentWindow,
				ppObject=ppShape,
			)
			otherLabel = otherShape.name
			otherRoleText = otherShape.roleText
			otherLabel = " ".join(x for x in (otherLabel, otherRoleText) if x)
			if not otherLabel:
				# Translators:   an unlabelled item in Powerpoint another shape is overlapping
				otherLabel = _("other item")
			info["label"] = otherLabel
			info["otherIsBehind"] = otherIsBehind
			info["overlapsOtherLeftBy"] = right - otherLeft if right < otherRight else 0
			info["overlapsOtherTopBy"] = bottom - otherTop if bottom < otherBottom else 0
			info["overlapsOtherRightBy"] = otherRight - left if otherLeft < left else 0
			info["overlapsOtherBottomBy"] = otherBottom - top if otherTop < top else 0
			if otherIsBehind:
				behindInfo = info
			else:
				infrontInfo = info
				break
		self._overlapInfo = behindInfo, infrontInfo
		return self._overlapInfo

	def _getOverlapText(self):
		textList = []
		for otherInfo in self._overlapInfo:
			if otherInfo is None:
				continue
			otherIsBehind = otherInfo["otherIsBehind"]
			otherLabel = otherInfo["label"]
			total = True
			overlapsOtherLeftBy = otherInfo["overlapsOtherLeftBy"]
			if overlapsOtherLeftBy > 0:
				total = False
				if otherIsBehind:
					textList.append(
						ngettext(
							# Translators: A message when a shape is in front of another shape on a PowerPoint slide
							"covers left of {otherShape} by {distance:.3g} point",
							"covers left of {otherShape} by {distance:.3g} points",
							overlapsOtherLeftBy,
						).format(otherShape=otherLabel, distance=overlapsOtherLeftBy),
					)
				else:
					textList.append(
						ngettext(
							# Translators: A message when a shape is behind another shape on a PowerPoint slide
							"behind left of {otherShape} by {distance:.3g} point",
							"behind left of {otherShape} by {distance:.3g} points",
							overlapsOtherLeftBy,
						).format(otherShape=otherLabel, distance=overlapsOtherLeftBy),
					)
			overlapsOtherTopBy = otherInfo["overlapsOtherTopBy"]
			if overlapsOtherTopBy > 0:
				total = False
				if otherIsBehind:
					textList.append(
						ngettext(
							# Translators: A message when a shape is in front of another shape on a PowerPoint slide
							"covers top of {otherShape} by {distance:.3g} point",
							"covers top of {otherShape} by {distance:.3g} points",
							overlapsOtherTopBy,
						).format(otherShape=otherLabel, distance=overlapsOtherTopBy),
					)
				else:
					textList.append(
						ngettext(
							# Translators: A message when a shape is behind another shape on a PowerPoint slide
							"behind top of {otherShape} by {distance:.3g} point",
							"behind top of {otherShape} by {distance:.3g} points",
							overlapsOtherTopBy,
						).format(otherShape=otherLabel, distance=overlapsOtherTopBy),
					)
			overlapsOtherRightBy = otherInfo["overlapsOtherRightBy"]
			if overlapsOtherRightBy > 0:
				total = False
				if otherIsBehind:
					textList.append(
						ngettext(
							# Translators: A message when a shape is in front of another shape on a PowerPoint slide
							"covers right of {otherShape} by {distance:.3g} point",
							"covers right of {otherShape} by {distance:.3g} points",
							overlapsOtherRightBy,
						).format(otherShape=otherLabel, distance=overlapsOtherRightBy),
					)
				else:
					textList.append(
						ngettext(
							# Translators: A message when a shape is behind another shape on a PowerPoint slide
							"behind right of {otherShape} by {distance:.3g} point",
							"behind right of {otherShape} by {distance:.3g} points",
							overlapsOtherRightBy,
						).format(otherShape=otherLabel, distance=overlapsOtherRightBy),
					)
			overlapsOtherBottomBy = otherInfo["overlapsOtherBottomBy"]
			if overlapsOtherBottomBy > 0:
				total = False
				if otherIsBehind:
					textList.append(
						ngettext(
							# Translators: A message when a shape is in front of another shape on a PowerPoint slide
							"covers bottom of {otherShape} by {distance:.3g} point",
							"covers bottom of {otherShape} by {distance:.3g} points",
							overlapsOtherBottomBy,
						).format(otherShape=otherLabel, distance=overlapsOtherBottomBy),
					)
				else:
					textList.append(
						ngettext(
							# Translators: A message when a shape is behind another shape on a PowerPoint slide
							"behind bottom of {otherShape} by {distance:.3g} point",
							"behind bottom of {otherShape} by {distance:.3g} points",
							overlapsOtherBottomBy,
						).format(otherShape=otherLabel, distance=overlapsOtherBottomBy),
					)
			if total:
				if otherIsBehind:
					# Translators: A message when a shape is in front of another shape on a PowerPoint slide
					textList.append(_("covers  {otherShape}").format(otherShape=otherLabel))
				else:
					# Translators: A message when a shape is behind another shape on a PowerPoint slide
					textList.append(_("behind {otherShape}").format(otherShape=otherLabel))
		return ", ".join(textList)

	def _get__edgeDistances(self):
		slideWidth = self.appModule._ppApplication.activePresentation.pageSetup.slideWidth
		slideHeight = self.appModule._ppApplication.activePresentation.pageSetup.slideHeight
		leftDistance = self.ppObject.left
		topDistance = self.ppObject.top
		rightDistance = slideWidth - (leftDistance + self.ppObject.width)
		bottomDistance = slideHeight - (topDistance + self.ppObject.height)
		self._edgeDistances = (leftDistance, topDistance, rightDistance, bottomDistance)
		return self._edgeDistances

	def _getShapeLocationText(self, left=False, top=False, right=False, bottom=False):
		leftDistance, topDistance, rightDistance, bottomDistance = self._edgeDistances
		offSlideList = []
		onSlideList = []
		if left:
			if leftDistance >= 0:
				onSlideList.append(
					ngettext(
						# Translators: For a shape within a PowerPoint Slide, this is the distance in points from the shape's
						# left edge to the slide's left edge
						"{distance:.3g} point from left slide edge",
						"{distance:.3g} points from left slide edge",
						leftDistance,
					).format(distance=leftDistance),
				)
			else:
				offSlideList.append(
					ngettext(
						# Translators: For a shape too far off the left edge of a PowerPoint Slide, this is the distance in
						# points from the shape's left edge (off the slide) to the slide's left edge (where the slide starts)
						"Off left slide edge by {distance:.3g} point",
						"Off left slide edge by {distance:.3g} points",
						-leftDistance,
					).format(distance=-leftDistance),
				)
		if top:
			if topDistance >= 0:
				onSlideList.append(
					ngettext(
						# Translators: For a shape within a PowerPoint Slide, this is the distance in points from the shape's
						# top edge to the slide's top edge
						"{distance:.3g} point from top slide edge",
						"{distance:.3g} points from top slide edge",
						topDistance,
					).format(distance=topDistance),
				)
			else:
				offSlideList.append(
					ngettext(
						# Translators: For a shape too far off the top edge of a PowerPoint Slide, this is the distance in
						# points from the shape's top edge (off the slide) to the slide's top edge (where the slide starts)
						"Off top slide edge by {distance:.3g} point",
						"Off top slide edge by {distance:.3g} points",
						-topDistance,
					).format(distance=-topDistance),
				)
		if right:
			if rightDistance >= 0:
				onSlideList.append(
					ngettext(
						# Translators: For a shape within a PowerPoint Slide, this is the distance in points from the shape's
						# right edge to the slide's right edge
						"{distance:.3g} point from right slide edge",
						"{distance:.3g} points from right slide edge",
						rightDistance,
					).format(distance=rightDistance),
				)
			else:
				offSlideList.append(
					ngettext(
						# Translators: For a shape too far off the right edge of a PowerPoint Slide, this is the distance in
						# points from the shape's right edge (off the slide) to the slide's right edge (where the slide starts)
						"Off right slide edge by {distance:.3g} point",
						"Off right slide edge by {distance:.3g} points",
						-rightDistance,
					).format(distance=-rightDistance),
				)
		if bottom:
			if bottomDistance >= 0:
				onSlideList.append(
					ngettext(
						# Translators: For a shape within a PowerPoint Slide, this is the distance in points from the shape's
						# bottom edge to the slide's bottom edge
						"{distance:.3g} point from bottom slide edge",
						"{distance:.3g} points from bottom slide edge",
						bottomDistance,
					).format(distance=bottomDistance),
				)
			else:
				offSlideList.append(
					ngettext(
						# Translators: For a shape too far off the bottom edge of a PowerPoint Slide, this is the distance in
						# points from the shape's bottom edge (off the slide) to the slide's bottom edge (where the slide starts)
						"Off bottom slide edge by {distance:.3g} point",
						"Off bottom slide edge by {distance:.3g} points",
						-bottomDistance,
					).format(distance=-bottomDistance),
				)
		return ", ".join(offSlideList + onSlideList)

	def _get_locationText(self):
		textList = []
		text = self._getOverlapText()
		if text:
			textList.append(text)
		text = self._getShapeLocationText(True, True, True, True)
		if text:
			textList.append(text)
		return ", ".join(textList)

	def _clearLocationCache(self):
		try:
			del self._overlapInfo
		except AttributeError:
			pass
		try:
			del self._edgeDistances
		except AttributeError:
			pass

	def script_moveHorizontal(self, gesture):
		gesture.send()
		if scriptHandler.isScriptWaiting():
			return
		self._clearLocationCache()
		textList = []
		text = self._getOverlapText()
		if text:
			textList.append(text)
		text = self._getShapeLocationText(left=True, right=True)
		if text:
			textList.append(text)
		ui.message(", ".join(textList))

	def script_moveVertical(self, gesture):
		gesture.send()
		if scriptHandler.isScriptWaiting():
			return
		self._clearLocationCache()
		textList = []
		text = self._getOverlapText()
		if text:
			textList.append(text)
		text = self._getShapeLocationText(top=True, bottom=True)
		if text:
			textList.append(text)
		ui.message(", ".join(textList))

	def _get_ppPlaceholderType(self):
		try:
			return self.ppObject.placeholderFormat.type
		except comtypes.COMError:
			return None

	def _get_location(self):
		pointLeft = self.ppObject.left
		pointTop = self.ppObject.top
		pointWidth = self.ppObject.width
		pointHeight = self.ppObject.height
		left = self.documentWindow.ppObjectModel.pointsToScreenPixelsX(pointLeft)
		top = self.documentWindow.ppObjectModel.pointsToScreenPixelsY(pointTop)
		right = self.documentWindow.ppObjectModel.pointsToScreenPixelsX(pointLeft + pointWidth)
		bottom = self.documentWindow.ppObjectModel.pointsToScreenPixelsY(pointTop + pointHeight)
		return RectLTRB(left, top, right, bottom).toLTWH()

	def _get_ppShapeType(self):
		"""Fetches and caches the type of this shape."""
		self.ppShapeType = self.ppObject.type
		return self.ppShapeType

	def _get_ppAutoShapeType(self):
		"""Fetches and caches the auto type of this shape."""
		self.ppAutoShapeType = self.ppObject.autoShapeType
		return self.ppAutoShapeType

	def _get_ppMediaType(self):
		"""Fetches and caches the media type of this shape."""
		self.ppMediaType = self.ppObject.mediaType
		return self.ppMediaType

	def _get_name(self):
		"""The name is calculated firstly from the object's title, otherwize if its a generic shape, then  part of its programmatic name is used."""
		# Powerpoint 2003 shape objects do not have a title property
		try:
			title = self.ppObject.title
		except comtypes.COMError:
			title = None
		if title:
			return title
		# Provide a meaningful label for placeholders from slide templates
		if self.ppShapeType == msoPlaceholder:
			label = ppPlaceholderLabels.get(self.ppPlaceholderType)
			if label:
				return label
		# Label action buttons like next and previous etc
		ppAutoShapeType = self.ppAutoShapeType
		label = msoAutoShapeTypes.msoAutoShapeTypeToActionLabel.get(ppAutoShapeType)
		return label

	def _isEqual(self, other):
		return super()._isEqual(other) and self.ppObject.ID == other.ppObject.ID

	def _get_description(self):
		return self.ppObject.alternativeText

	def _get_role(self):
		ppShapeType = self.ppShapeType
		# handle specific media types
		if ppShapeType == msoMedia:
			ppMediaType = self.ppMediaType
			if ppMediaType == ppVideo:
				return controlTypes.Role.VIDEO
			elif ppMediaType == ppAudio:
				return controlTypes.Role.AUDIO
		role = msoShapeTypesToNVDARoles.get(self.ppShapeType, controlTypes.Role.SHAPE)
		if role == controlTypes.Role.SHAPE:
			ppAutoShapeType = self.ppAutoShapeType
			role = msoAutoShapeTypes.msoAutoShapeTypeToRole.get(ppAutoShapeType, controlTypes.Role.SHAPE)
		return role

	def _get_roleText(self):
		if self.role != controlTypes.Role.SHAPE:
			return None
		ppAutoShapeType = self.ppAutoShapeType
		return msoAutoShapeTypes.msoAutoShapeTypeToRoleText.get(ppAutoShapeType)

	def _get_value(self):
		if self.ppObject.hasTextFrame:
			return self.ppObject.textFrame.textRange.text

	def _get_states(self):
		states = super().states
		if self._overlapInfo[1] is not None:
			states.add(controlTypes.State.OBSCURED)
		if any(x for x in self._edgeDistances if x < 0):
			states.add(controlTypes.State.OFFSCREEN)
		return states

	def _get_mathMl(self):
		try:
			import mathType
		except:  # noqa: E722
			raise LookupError("MathType not installed")
		obj = self.ppObject.OLEFormat
		try:
			# Don't call RunForConversion, as this seems to make focus bounce.
			# We don't seem to need it for PowerPoint anyway.
			return mathType.getMathMl(obj, runForConversion=False)
		except:  # noqa: E722
			raise LookupError("Couldn't get MathML from MathType")

	def _get_linkData(self) -> _LinkData | None:
		mouseClickSetting = self.ppObject.ActionSettings(ppMouseClick)
		if mouseClickSetting.action == ppActionHyperlink:
			if self.value:
				text = f"{self.roleText} {self.value}"
			else:
				text = self.roleText
			return _LinkData(
				displayText=text,
				destination=mouseClickSetting.Hyperlink.Address,
			)
			return None

	__gestures = {  # noqa: RUF012
		"kb:leftArrow": "moveHorizontal",
		"kb:rightArrow": "moveHorizontal",
		"kb:upArrow": "moveVertical",
		"kb:downArrow": "moveVertical",
		"kb:shift+leftArrow": "moveHorizontal",
		"kb:shift+rightArrow": "moveHorizontal",
		"kb:shift+upArrow": "moveVertical",
		"kb:shift+downArrow": "moveVertical",
		"kb:enter": "selectionChange",
		"kb:f2": "selectionChange",
	}


class ChartShape(Shape):
	"""
	A PowerPoint Shape that holds an MS Office Chart.
	When focused, press enter to interact with the actual chart.
	"""

	def _get_name(self):
		chartObj = self.chart.officeChartObject
		if chartObj.hasTitle:
			return chartObj.chartTitle.text
		return super().name

	role = controlTypes.Role.CHART

	def _get_chart(self):
		return OfficeChart(
			windowHandle=self.windowHandle,
			officeApplicationObject=self.ppObject.Application,
			officeChartObject=self.ppObject.chart,
			initialDocument=self,
		)

	def focusOnActiveDocument(self, chart):
		self.ppObject.select()
		eventHandler.executeEvent("gainFocus", self)

	def script_enterChart(self, gesture):
		eventHandler.executeEvent("gainFocus", self.chart)

	__gestures = {  # noqa: RUF012
		"kb:enter": "enterChart",
		"kb:space": "enterChart",
	}


class TextFrameTextInfo(textInfos.offsets.OffsetsTextInfo):
	"""
	TextInfo for a PowerPoint text frame,
	fetching its information from a TextRange in the PowerPoint object model.
	For more information about text ranges, see https://learn.microsoft.com/en-us/office/vba/api/powerpoint.textrange
	"""

	def _getCaretOffset(self) -> int:
		return self.obj.documentWindow.ppSelection.textRange.start - 1

	def _getSelectionOffsets(self) -> tuple[int, int]:
		sel = self.obj.documentWindow.ppSelection.textRange
		start = sel.start - 1
		end = start + sel.length
		return start, end

	def _getPptTextRange(
		self,
		start: int,
		end: int,
		clamp: bool = False,
	) -> comtypes.client.lazybind.Dispatch:
		"""
		Retrieves a text range from the PowerPoint object, with optional clamping of the start and end indices.
		:param start: The starting character index of the text range (zero based).
		:param end: The ending character index of the text range(zero based).
		:param clamp: If True, the start and end indices will be clamped to valid values within the text range. Defaults to False.
		:returns: The text range object as a comtypes.client.lazybind.Dispatch object.
		:raises ValueError: If the start index is greater than the end index.
		"""
		if not (start <= end):
			raise ValueError(
				f"start must be less than or equal to end. Got {start=}, {end=}.",
				stack_info=True,
			)
		maxLength = self._getStoryLength()
		# Having start = maxLength does not make sense, as there will be no selection if this is the case.
		if not (0 <= start < maxLength) and clamp:
			log.debugWarning(
				f"Got out of range {start=} (min 0, max {maxLength - 1}. Clamping.",
				stack_info=True,
			)
			start = max(0, min(start, maxLength - 1))
		# Having end = 0 does not make sense, as there will be no selection if this is the case.
		if not (0 < end <= maxLength) and clamp:
			log.debugWarning(f"Got out of range {end=} (min 1, max {maxLength}. Clamping.", stack_info=True)
			end = max(1, min(end, maxLength))
		# The TextRange.characters method is 1-indexed.
		return self.obj.ppObject.textRange.characters(start + 1, end - start)

	def _getTextRange(self, start: int, end: int) -> str:
		"""
		Retrieves the text content of a PowerPoint text range, replacing any newline characters with standard newline characters.
		:param start: The starting character index of the text range (zero based).
		:param end: The ending character index (zero based) of the text range.
		:returns: The text content of the specified text range, with newline characters normalized.
		"""
		return self._getPptTextRange(start, end).text.replace("\x0b", "\n")

	def _getStoryLength(self) -> int:
		return self.obj.ppObject.textRange.length

	def _getCharacterOffsets(self, offset: int) -> tuple[int, int]:
		range = self.obj.ppObject.textRange.characters(offset + 1, 1)
		start = range.start - 1
		end = start + range.length
		if start <= offset < end:
			return start, end
		return offset, offset + 1

	@staticmethod
	def _getOffsets(ranges: comtypes.client.lazybind.Dispatch, offset: int) -> tuple[int, int, int]:
		"""
		Retrieves the start and end offsets of a range of elements
		(e.g. words, lines, paragraphs) within a text range, given a specific offset.
		:param ranges: The collection of elements (e.g. words, lines, paragraphs) to search.
			These are retrieved by calling a method on the text range object, such as textRange.words(), textRange.lines(), or textRange.paragraphs().
		:param offset: The zero based character offset to search for within the text range.
		:Returns: A tuple containing the index of the element that contains the given offset, the zero based start offset of that element, and the zero based end offset of that element.
		"""
		for i, chunk in enumerate(ranges):
			start = chunk.start - 1
			end = start + chunk.length
			if start <= offset < end:
				return i, start, end
		return 0, offset, offset + 1

	def _getWordOffsets(self, offset) -> tuple[int, int]:
		return self._getOffsets(self.obj.ppObject.textRange.words(), offset)[1:]

	def _getLineNumFromOffset(self, offset: int) -> int:
		return self._getOffsets(self.obj.ppObject.textRange.lines(), offset)[0]

	def _getLineOffsets(self, offset: int) -> tuple[int, int]:
		return self._getOffsets(self.obj.ppObject.textRange.lines(), offset)[1:]

	def _getParagraphOffsets(self, offset: int) -> tuple[int, int]:
		return self._getOffsets(self.obj.ppObject.textRange.paragraphs(), offset)[1:]

	def _getSentenceOffsets(self, offset: int) -> tuple[int, int]:
		return self._getOffsets(self.obj.ppObject.textRange.sentences(), offset)[1:]

	def _getBoundingRectFromOffset(self, offset: int) -> RectLTRB:
		range = self.obj.ppObject.textRange.characters(offset + 1, 1)
		try:
			rangeLeft = range.BoundLeft
			rangeTop = range.boundTop
			rangeWidth = range.BoundWidth
			rangeHeight = range.BoundHeight
		except comtypes.COMError as e:
			raise LookupError from e
		left = self.obj.documentWindow.ppObjectModel.pointsToScreenPixelsX(rangeLeft)
		top = self.obj.documentWindow.ppObjectModel.pointsToScreenPixelsY(rangeTop)
		right = self.obj.documentWindow.ppObjectModel.pointsToScreenPixelsX(rangeLeft + rangeWidth)
		bottom = self.obj.documentWindow.ppObjectModel.pointsToScreenPixelsY(rangeTop + rangeHeight)
		return RectLTRB(left, top, right, bottom)

	def _getCurrentRun(
		self,
		offset: int,
	) -> tuple[comtypes.client.lazybind.Dispatch | None, int, int]:
		runs = self.obj.ppObject.textRange.runs()
		for run in runs:
			start = run.start - 1
			end = start + run.length
			if start <= offset < end:
				startOffset = start
				endOffset = end
				curRun = run
				break
		else:
			curRun, startOffset, endOffset = None, 0, 0
		return curRun, startOffset, endOffset

	def _getFormatFieldAndOffsets(
		self,
		offset: int,
		formatConfig: dict[str, Any],
		calculateOffsets: bool = True,
	) -> tuple[textInfos.FormatField, tuple[int, int]]:
		formatField = textInfos.FormatField()
		curRun = None
		if calculateOffsets:
			curRun, startOffset, endOffset = self._getCurrentRun(self)
		if not curRun:
			curRun = self.obj.ppObject.textRange.characters(offset + 1)
			startOffset, endOffset = offset, self._endOffset
		if (
			self._startOffset == 0
			or offset == self._startOffset
			and self._getTextRange(offset - 1, offset).startswith("\n")
		):
			b = curRun.paragraphFormat.bullet
			bulletText = getBulletText(b)
			if bulletText:
				formatField["line-prefix"] = bulletText
		font = curRun.font
		if formatConfig["reportFontName"]:
			formatField["font-name"] = font.name
		if formatConfig["reportFontSize"]:
			# Translators: Abbreviation for points, a measurement of font size.
			formatField["font-size"] = pgettext("font size", "%s pt") % font.size
		if formatConfig["fontAttributeReporting"]:
			formatField["bold"] = bool(font.bold)
			formatField["italic"] = bool(font.italic)
			formatField["underline"] = bool(font.underline)
		if formatConfig["reportSuperscriptsAndSubscripts"]:
			if font.subscript:
				formatField["text-position"] = TextPosition.SUBSCRIPT
			elif font.superscript:
				formatField["text-position"] = TextPosition.SUPERSCRIPT
			else:
				formatField["text-position"] = TextPosition.BASELINE
		if formatConfig["reportColor"]:
			formatField["color"] = colors.RGB.fromCOLORREF(font.color.rgb)
		if formatConfig["reportLinks"] and curRun.actionSettings(ppMouseClick).action == ppActionHyperlink:
			formatField["link"] = True
		return formatField, (startOffset, endOffset)

	def _getLinkDataAtCaretPosition(self) -> _LinkData | None:
		offset = self._getCaretOffset()
		curRun, _startOffset, _endOffset = self._getCurrentRun(offset)
		mouseClickSetting = curRun.actionSettings(ppMouseClick)
		if mouseClickSetting.action == ppActionHyperlink:
			return textInfos._LinkData(
				displayText=mouseClickSetting.Hyperlink.TextToDisplay,
				destination=mouseClickSetting.Hyperlink.Address,
			)
		return None

	def _setCaretOffset(self, offset: int) -> None:
		return self._setSelectionOffsets(offset, offset)

	def _setSelectionOffsets(self, start: int, end: int) -> None:
		self._getPptTextRange(start, end, clamp=True).select()


class Table(Shape):
	"""Represents the table shape in Powerpoint. Provides row and column counts."""

	def _get_ppTable(self):
		self.ppTable = self.ppObject.table
		return self.ppTable

	def _get_columnCount(self):
		return self.ppTable.columns.count

	def _get_rowCount(self):
		return self.ppTable.rows.count


class TableCell(PpObject):
	"""Represents a table cell in Powerpoint. Accepts a table and a row and column number as this cannot be calculated directly."""

	name = None
	role = controlTypes.Role.TABLECELL

	def _isEqual(self, other):
		return self.table == other.table and (self.columnNumber, self.rowNumber) == (
			other.columnNumber,
			other.rowNumber,
		)

	def __init__(
		self,
		windowHandle=None,
		documentWindow=None,
		ppObject=None,
		table=None,
		rowNumber=None,
		columnNumber=None,
	):
		self.parent = self.table = table
		self.columnNumber = columnNumber
		self.rowNumber = rowNumber
		super().__init__(
			windowHandle=windowHandle,
			documentWindow=documentWindow,
			ppObject=ppObject,
		)


class TextFrame(EditableTextWithoutAutoSelectDetection, PpObject):
	"""Represents a Text frame in Powerpoint. Provides a suitable TextInfo."""

	TextInfo = TextFrameTextInfo

	def __init__(self, windowHandle=None, documentWindow=None, ppObject=None):
		super().__init__(
			windowHandle=windowHandle,
			documentWindow=documentWindow,
			ppObject=ppObject,
		)
		# EditableText* wasn't added as an overlay,
		# so initOverlayClass doesn't get called automatically.
		# #5360: EditableText.initOverlayClass gives us announcement of new line text.
		EditableText.initOverlayClass(self)
		EditableTextWithoutAutoSelectDetection.initClass(self)

	def _isEqual(self, other):
		return super()._isEqual(other) and self.ppObject.parent.ID == other.ppObject.parent.ID

	name = None
	role = controlTypes.Role.EDITABLETEXT
	states = {controlTypes.State.MULTILINE}  # noqa: RUF012

	def _get_parent(self):
		parent = self.ppObject.parent
		if parent:
			return Shape(windowHandle=self.windowHandle, documentWindow=self.documentWindow, ppObject=parent)

	def script_caret_backspaceCharacter(self, gesture):
		super().script_caret_backspaceCharacter(gesture)
		# #3231: The typedCharacter event is never fired for the backspace key.
		# Call it here so that speak typed words works as expected.
		self.event_typedCharacter("\b")


class TableCellTextFrame(TextFrame):
	"""Represents a text frame inside a table cell in Powerpoint. Specifially supports the caret jumping into another cell with tab or arrows."""

	def _isEqual(self, other):
		return self.parent == other.parent

	__gestures = {  # noqa: RUF012
		"kb:tab": "selectionChange",
		"kb:shift+tab": "selectionChange",
	}


class NotesTextFrame(TextFrame):
	def _get_parent(self):
		return self.documentWindow


@dataclass
class ControlSpan:
	start: int
	end: int
	field: textInfos.ControlField
	depth: int = 0  # Used to ensure outer containers (e.g. TABLE) open before inner ones (TABLECELL)

@dataclass
class LocationSpan:
	start: int
	end: int
	textRange: Any = None  # PowerPoint COM TextRange for lazy character-level bounds
	comStartOffset: int = 0  # Offset delta if bullet prefix was prepended
	fallbackShape: Any = None  # Shape or cell shape for fallback bounding box


@dataclass
class SlideShowDocument:
	text: str
	spans: list[ControlSpan] = field(default_factory=list)
	# Maps tableID -> {(row, col): ControlSpan} for fast Ctrl+Alt+Arrow table navigation
	tableCells: dict[int, dict[tuple[int, int], ControlSpan]] = field(default_factory=dict)
	locations: list[LocationSpan] = field(default_factory=list)
	scale: float | None = None
	originX: float = 0.0
	originY: float = 0.0


class SlideShowTreeInterceptorTextInfo(NVDAObjectTextInfo):
	"""The TextInfo for Slide Show treeInterceptors. Reads structured spans from slideDocument."""

	def _getStoryText(self):
		return self.obj.rootNVDAObject.slideDocument.text

	def _getCaretOffset(self) -> int:
		return getattr(self.obj, "_caretOffset", 0)

	def _getSelectionOffsets(self) -> tuple[int, int]:
		return getattr(self.obj, "_selectionOffsets", (0, 0))

	def _setSelectionOffsets(self, start: int, end: int) -> None:
		storyLen = self._getStoryLength()
		start = max(0, min(start, storyLen))
		end = max(0, min(end, storyLen))
		self.obj._selectionOffsets = (start, end)
		self.obj._caretOffset = start

	def _toScreenRect(
		self,
		doc: SlideShowDocument,
		ptLeft: float,
		ptTop: float,
		ptWidth: float,
		ptHeight: float,
	) -> RectLTWH:
		return RectLTWH(
			round(doc.originX + ptLeft * doc.scale),
			round(doc.originY + ptTop * doc.scale),
			max(1, round(ptWidth * doc.scale)),
			max(1, round(ptHeight * doc.scale)),
		)
	
	def _get_boundingRects(self) -> list[RectLTWH]:
		if self.obj.rootNVDAObject.hasIrrelevantLocation:
			raise LookupError("Object is off screen, invisible or has no location")
		doc = self.obj.rootNVDAObject.slideDocument
		if doc.scale is None:
			return [self.obj.rootNVDAObject.location]
	
		start = self._startOffset
		end = max(start + 1, self._endOffset)
		for loc in doc.locations:
			if loc.start <= start < loc.end:
				if loc.textRange is not None:
					localStart = max(1, start - loc.start - loc.comStartOffset + 1)
					localLen = max(1, min(end, loc.end) - max(start, loc.start + loc.comStartOffset))
					try:
						charRange = loc.textRange.characters(localStart, localLen)
						return [
							self._toScreenRect(
								doc,
								charRange.boundLeft,
								charRange.boundTop,
								charRange.boundWidth,
								charRange.boundHeight,
							),
						]
					except comtypes.COMError:
						pass
				if loc.fallbackShape is not None:
					try:
						s = loc.fallbackShape
						return [self._toScreenRect(doc, s.left, s.top, s.width, s.height)]
					except comtypes.COMError:
						pass
				break
	
		return [self.obj.rootNVDAObject.location]
	
	def _getOffsetsFromNVDAObject(self, obj):
		if obj == self.obj.rootNVDAObject:
			return (0, self._getStoryLength())
		raise LookupError

	def _get_NVDAObjectAtStart(self):
		return self.obj.rootNVDAObject

	def _get_focusableNVDAObjectAtStart(self):
		return self.obj.rootNVDAObject

	def getTextWithFields(self, formatConfig: dict | None = None) -> textInfos.TextInfo.TextWithFieldsT:
		doc = self.obj.rootNVDAObject.slideDocument
		text = doc.text
		startOffset = self._startOffset
		endOffset = self._endOffset

		if startOffset > endOffset:
			return []

		if startOffset == endOffset:
			enclosing = [s for s in doc.spans if s.start <= startOffset < s.end]
			enclosing.sort(key=lambda s: (s.depth, s.start))
			out: textInfos.TextInfo.TextWithFieldsT = []
			for span in enclosing:
				fieldCopy = textInfos.ControlField(span.field)
				if span.start == startOffset:
					fieldCopy["_startOfNode"] = True
				out.append(textInfos.FieldCommand("controlStart", fieldCopy))
			for _span in reversed(enclosing):
				out.append(textInfos.FieldCommand("controlEnd", None))
			return out

		events: list[tuple[int, bool, int, textInfos.ControlField | None]] = []
		for span in doc.spans:
			if span.end <= startOffset or span.start >= endOffset:
				continue
			evStart = max(span.start, startOffset)
			evEnd = min(span.end, endOffset)
			fieldCopy = textInfos.ControlField(span.field)
			if span.start >= startOffset:
				fieldCopy["_startOfNode"] = True
			events.append((evStart, True, span.depth, fieldCopy))
			events.append((evEnd, False, -span.depth, None))

		events.sort(key=lambda e: (e[0], e[1], e[2]))

		out = []
		curOffset = startOffset
		for evOffset, isStart, _order, field in events:
			if evOffset > curOffset:
				out.append(text[curOffset:evOffset])
				curOffset = evOffset
			if isStart:
				out.append(textInfos.FieldCommand("controlStart", field))
			else:
				out.append(textInfos.FieldCommand("controlEnd", None))

		if curOffset < endOffset:
			out.append(text[curOffset:endOffset])

		return out

	def _getLinkDataAtCaretPosition(self) -> _LinkData | None:
		offset = self._getCaretOffset()
		doc = self.obj.rootNVDAObject.slideDocument
		for span in reversed(doc.spans):
			if span.field.get("role") == controlTypes.Role.LINK and span.start <= offset < span.end:
				href = span.field.get("value")
				if href:
					return _LinkData(
						displayText=doc.text[span.start : span.end],
						destination=href,
					)
		return None

	def getMathMl(self, field):
		try:
			import mathType
		except:  # noqa: E722
			raise LookupError("MathType not installed")
		try:
			# Don't call RunForConversion, as this seems to make focus bounce.
			# We don't seem to need it for PowerPoint anyway.
			return mathType.getMathMl(field["oleFormat"], runForConversion=False)
		except:  # noqa: E722
			raise LookupError("Couldn't get MathML from MathType")


class SlideShowElementsListDialog(ElementsListDialog):
	ELEMENT_TYPES = tuple(
		et for et in ElementsListDialog.ELEMENT_TYPES if et[0] in ("link", "heading")
	)


class SlideShowTreeInterceptor(BrowseModeDocumentTreeInterceptor):
	"""A BrowseMode TreeInterceptor for Slide show content supporting quick navigation and table navigation."""

	TextInfo = SlideShowTreeInterceptorTextInfo

	def _getInitialCaretPos(self):
		return textInfos.POSITION_FIRST

	def _get_isAlive(self):
		return winUser.isWindow(self.rootNVDAObject.windowHandle)

	def __contains__(self, obj):
		return isinstance(obj, Window) and obj.windowHandle == self.rootNVDAObject.windowHandle

	def scrollIntoView(self):
		pass

	def reportNewSlide(self, suppressSayAll: bool = False):
		"""Reports a new slide, activating say all when appropriate.
		:param suppressSayAll: When say all should be suppressed always, e.g.
			because tree interceptor gets focus multiple times.
		"""
		self._caretOffset = 0
		self._selectionOffsets = (0, 0)
		firstPos = self.makeTextInfo(textInfos.POSITION_FIRST)
		self.selection = firstPos
		doSayAll = not suppressSayAll and config.conf["virtualBuffers"]["autoSayAllOnPageLoad"]
		if doSayAll:
			sayAll.SayAllHandler.readText(sayAll.CURSOR.CARET)
		else:
			info = self.selection
			if not info.isCollapsed:
				speech.speakPreselectedText(info.text)
			else:
				info.expand(textInfos.UNIT_LINE)
				speech.speakTextInfo(info, reason=controlTypes.OutputReason.CARET, unit=textInfos.UNIT_LINE)

	# --- Quick Navigation (_iterNodesByType) ---

	_nodeTypeToRoles: dict[str, set[controlTypes.Role]] = {
		"heading": {controlTypes.Role.HEADING},
		"table": {controlTypes.Role.TABLE},
		"list": {controlTypes.Role.LIST},
		"listItem": {controlTypes.Role.LISTITEM},
		"graphic": {controlTypes.Role.GRAPHIC, controlTypes.Role.CHART, controlTypes.Role.DIAGRAM},
		"link": {controlTypes.Role.LINK},
	}

	def _get_ElementsListDialog(self):
		return SlideShowElementsListDialog

	def _iterNodesByType(
		self,
		nodeType: str,
		direction: str = "next",
		pos: textInfos.TextInfo | None = None,
	):
		requiredLevel = None
		if nodeType.startswith("heading") and nodeType[7:].isdigit():
			requiredLevel = int(nodeType[7:])
			targetRoles = {controlTypes.Role.HEADING}
		else:
			targetRoles = self._nodeTypeToRoles.get(nodeType)
		if not targetRoles:
			raise NotImplementedError

		doc = self.rootNVDAObject.slideDocument
		matchingSpans = [
			span
			for span in doc.spans
			if span.field.get("role") in targetRoles
			and (requiredLevel is None or span.field.get("level") == requiredLevel)
		]

		if pos is not None:
			curOffset = pos._startOffset
			if direction == "next":
				matchingSpans = [s for s in matchingSpans if s.start > curOffset]
			elif direction == "previous":
				matchingSpans = [s for s in matchingSpans if s.start < curOffset]
				matchingSpans.reverse()
			elif direction == "up":
				matchingSpans = [s for s in matchingSpans if s.start < curOffset <= s.end]
				matchingSpans.reverse()
		elif direction == "previous":
			matchingSpans.reverse()

		for span in matchingSpans:
			info = self.makeTextInfo(textInfos.offsets.Offsets(span.start, span.end))
			yield TextInfoQuickNavItem(nodeType, self, info)

	# --- Table Navigation (DocumentWithTableNavigation) ---

	def _getTableCellAt(
		self,
		tableID: int,
		startPos: textInfos.TextInfo,
		row: int,
		column: int,
	) -> textInfos.TextInfo:
		doc = self.rootNVDAObject.slideDocument
		cellMap = doc.tableCells.get(tableID)
		if not cellMap:
			raise LookupError(f"Unknown tableID {tableID}")
		cellSpan = cellMap.get((row, column))
		if not cellSpan:
			raise LookupError(f"No cell at ({row}, {column})")
		return self.makeTextInfo(textInfos.offsets.Offsets(cellSpan.start, cellSpan.end))

	# --- Link Activation & Slideshow Gestures ---

	def _activatePosition(self, info: textInfos.TextInfo | None = None) -> bool:
		if info is None:
			info = self.selection
		offset = info._startOffset
		doc = self.rootNVDAObject.slideDocument
		for span in reversed(doc.spans):
			if span.start <= offset < span.end:
				role = span.field.get("role")
				if role == controlTypes.Role.MATH:
					import mathPres

					try:
						mathMl = info.getMathMl(span.field)
						mathPres.interactWithMathMl(mathMl)
					except (NotImplementedError, LookupError):
						pass
					return True
				if role == controlTypes.Role.LINK:
					href = span.field.get("value")
					if href:
						try:
							os.startfile(href)
						except OSError:
							parts = href.split(",")
							if len(parts) >= 2 and parts[1].isdigit():
								self.rootNVDAObject.ppObjectModel.view.gotoSlide(int(parts[1]))
								self.rootNVDAObject.handleSlideChange()
					return True
		return False

	def script_activatePosition(self, gesture):
		if not self._activatePosition(self.selection):
			self.script_slideChange(gesture)

	@scriptHandler.script(
		description=_(
			# Translators: The description for a script
			"Toggles between reporting the speaker notes or the actual slide content. This does not change"
			" what is visible on-screen, but only what the user can read with NVDA",
		),
		category=SCRCAT_POWERPOINT,
	)
	def script_toggleNotesMode(self, gesture):
		self.rootNVDAObject.notesMode = not self.rootNVDAObject.notesMode
		self.rootNVDAObject.handleSlideChange()

	def script_slideChange(self, gesture):
		gesture.send()
		self.rootNVDAObject.handleSlideChange()

	__gestures = {  # noqa: RUF012
		"kb:space": "slideChange",
		"kb:backspace": "slideChange",
		"kb:pageUp": "slideChange",
		"kb:pageDown": "slideChange",
		"kb:control+shift+s": "toggleNotesMode",
	}


class SlideShowDocumentBuilder:
	def __init__(self, ppContainer, windowLocation: RectLTWH | None = None, isNotes: bool = False):
	
		self.ppContainer = ppContainer
		self._chunks: list[str] = []
		self._textLen: int = 0
		self._spans: list[ControlSpan] = []
		self._tableCells: dict[int, dict[tuple[int, int], ControlSpan]] = {}
		self._nextTableID: int = 1
		self._locations: list[LocationSpan] = []
		self._scale: float | None = None
		self._originX: float = 0.0
		self._originY: float = 0.0
		if windowLocation and not isNotes:
			try:
				pres = ppContainer.parent
				slideW = pres.pageSetup.slideWidth
				slideH = pres.pageSetup.slideHeight
				if slideW > 0 and slideH > 0:
					self._scale = min(windowLocation.width / slideW, windowLocation.height / slideH)
					self._originX = windowLocation.left + (windowLocation.width - slideW * self._scale) / 2.0
					self._originY = windowLocation.top + (windowLocation.height - slideH * self._scale) / 2.0
			except comtypes.COMError:
				pass

	def _appendText(self, text: str) -> tuple[int, int]:
		start = self._textLen
		self._chunks.append(text)
		self._textLen += len(text)
		return start, self._textLen

	def _appendNewline(self):
		if self._textLen > 0 and not self._chunks[-1].endswith("\n"):
			self._appendText("\n")

	def _addSpan(self, start: int, end: int, controlField: textInfos.ControlField, depth: int = 0):
		if end > start:
			self._spans.append(ControlSpan(start=start, end=end, field=controlField, depth=depth))

	def _getHeadingLevel(self, shape) -> int | None:
		try:
			if shape.type != msoPlaceholder:
				return None
			phType = shape.placeholderFormat.type
		except comtypes.COMError:
			return None
		if phType in (ppPlaceholderTitle, ppPlaceholderCenterTitle, ppPlaceholderVerticalTitle):
			return 1
		if phType == ppPlaceholderSubtitle:
			return 2
		return None

	def _getHyperlinkTarget(self, ppObj: Any) -> str | None:
		try:
			actionSetting = ppObj.actionSettings(ppMouseClick)
			if actionSetting.action == ppActionHyperlink:
				return actionSetting.hyperlink.address or actionSetting.hyperlink.subAddress
		except comtypes.COMError:
			pass
		return None

	def _processTextFrame(self, shape, headingLevel: int | None = None):
		try:
			paragraphs = shape.textFrame.textRange.paragraphs()
		except comtypes.COMError:
			return

		shapeHref = self._getHyperlinkTarget(shape)

		inList = False
		listStart = 0

		for p in paragraphs:
			try:
				rawText = p.text
			except comtypes.COMError:
				continue
			text = rawText.replace("\x0b", "\n").replace("\r", "\n").rstrip()
			if not text or text.isspace():
				continue

			try:
				bulletFormat = p.paragraphFormat.bullet
				bulletType = bulletFormat.type
				bulletText = getBulletText(bulletFormat)
			except comtypes.COMError:
				bulletType = 0
				bulletText = None

			try:
				indentLevel = p.indentLevel
			except comtypes.COMError:
				indentLevel = 1

			isBullet = bool(bulletType)

			if inList and not isBullet:
				self._addSpan(
					listStart,
					self._textLen,
					textInfos.ControlField(role=controlTypes.Role.LIST),
					depth=1,
				)
				inList = False

			if isBullet and not inList:
				inList = True
				listStart = self._textLen

			itemStart = self._textLen
			if bulletText:
				self._appendText(bulletText + " ")
			textStart = self._textLen

			# Walk runs inside the paragraph to detect run-level hyperlinks accurately
			emittedRuns = False
			try:
				runs = list(p.runs())
			except comtypes.COMError:
				runs = []

			if runs:
				for run in runs:
					try:
						runText = run.text.replace("\x0b", "\n").replace("\r", "\n")
					except comtypes.COMError:
						continue
					# Strip trailing paragraph newline on the last run
					if run is runs[-1]:
						runText = runText.rstrip("\n")
					if not runText:
						continue
					emittedRuns = True
					runStart, runEnd = self._appendText(runText)
					runHref = shapeHref or self._getHyperlinkTarget(run)
					if runHref:
						self._addSpan(
							runStart,
							runEnd,
							textInfos.ControlField(role=controlTypes.Role.LINK, value=runHref),
							depth=3,
						)

			if not emittedRuns:
				textStart, textEnd = self._appendText(text)
				if shapeHref:
					self._addSpan(
						textStart,
						textEnd,
						textInfos.ControlField(role=controlTypes.Role.LINK, value=shapeHref),
						depth=3,
					)

			itemEnd = self._textLen
			self._locations.append(
				LocationSpan(
					start=itemStart,
					end=self._textLen,
					textRange=p,
					comStartOffset=textStart - itemStart,
					fallbackShape=shape,
				),
			)
			self._appendNewline()

			if headingLevel is not None:
				self._addSpan(
					itemStart,
					itemEnd,
					textInfos.ControlField(role=controlTypes.Role.HEADING, level=headingLevel),
					depth=2,
				)
			elif isBullet:
				self._addSpan(
					itemStart,
					itemEnd,
					textInfos.ControlField(role=controlTypes.Role.LISTITEM, level=indentLevel),
					depth=2,
				)

		if inList:
			self._addSpan(
				listStart,
				self._textLen,
				textInfos.ControlField(role=controlTypes.Role.LIST),
				depth=1,
			)

	def _processTable(self, shape):
		try:
			table = shape.table
			rowCount = table.rows.count
			colCount = table.columns.count
		except comtypes.COMError:
			return

		try:
			firstRow = bool(table.firstRow)
		except comtypes.COMError:
			firstRow = False
		try:
			firstCol = bool(table.firstCol)
		except comtypes.COMError:
			firstCol = False

		tableID = self._nextTableID
		self._nextTableID += 1
		self._tableCells[tableID] = {}
		tableStart = self._textLen

		# Fetch cell shapes without touching broken properties like cellShape.id
		cellGrid: dict[tuple[int, int], Any] = {}
		for r in range(1, rowCount + 1):
			for c in range(1, colCount + 1):
				try:
					cellGrid[(r, c)] = table.cell(r, c).shape
				except comtypes.COMError:
					pass

		def _isSameMergedCell(shapeA: Any, shapeB: Any) -> bool:
			if shapeA is None or shapeB is None:
				return False
			try:
				return bool(shapeA == shapeB)
			except comtypes.COMError:
				return False

		visitedCoords: set[tuple[int, int]] = set()
		colHeaders: dict[int, str] = {}
		rowHeaders: dict[int, str] = {}

		for r in range(1, rowCount + 1):
			rowStart = self._textLen
			for c in range(1, colCount + 1):
				if (r, c) in visitedCoords:
					continue
				cellShape = cellGrid.get((r, c))
				if cellShape is None:
					continue

				# Detect horizontal and vertical merge spans
				colSpan = 1
				while c + colSpan <= colCount and _isSameMergedCell(
					cellShape,
					cellGrid.get((r, c + colSpan)),
				):
					colSpan += 1
				rowSpan = 1
				while r + rowSpan <= rowCount and _isSameMergedCell(
					cellShape,
					cellGrid.get((r + rowSpan, c)),
				):
					rowSpan += 1

				for dr in range(rowSpan):
					for dc in range(colSpan):
						visitedCoords.add((r + dr, c + dc))

				cellStart = self._textLen
				try:
					if cellShape.hasTextFrame:
						self._processTextFrame(cellShape)
				except comtypes.COMError:
					pass
				if self._textLen == cellStart:
					self._appendText(" ")
					self._appendNewline()
				cellEnd = self._textLen

				cellText = "".join(self._chunks)[cellStart:cellEnd].strip()
				if r == 1 and firstRow and cellText:
					for dc in range(colSpan):
						colHeaders[c + dc] = cellText
				if c == 1 and firstCol and cellText:
					for dr in range(rowSpan):
						rowHeaders[r + dr] = cellText

				cellAttrs: dict[str, Any] = {
					"table-id": tableID,
					"table-rownumber": r,
					"table-columnnumber": c,
				}
				if rowSpan > 1:
					cellAttrs["table-rowsspanned"] = rowSpan
				if colSpan > 1:
					cellAttrs["table-columnsspanned"] = colSpan

				if r == 1 and firstRow:
					cellRole = controlTypes.Role.TABLECOLUMNHEADER
				elif c == 1 and firstCol:
					cellRole = controlTypes.Role.TABLEROWHEADER
				else:
					cellRole = controlTypes.Role.TABLECELL

				if r > 1 and firstRow:
					headerText = colHeaders.get(c)
					if headerText:
						cellAttrs["table-columnheadertext"] = headerText
				if c > 1 and firstCol:
					headerText = rowHeaders.get(r)
					if headerText:
						cellAttrs["table-rowheadertext"] = headerText

				cellField = textInfos.ControlField(
					role=cellRole,
					**cellAttrs,
				)
				cellSpan = ControlSpan(start=cellStart, end=cellEnd, field=cellField, depth=3)
				self._spans.append(cellSpan)

				for dr in range(rowSpan):
					for dc in range(colSpan):
						self._tableCells[tableID][(r + dr, c + dc)] = cellSpan

			rowEnd = self._textLen
			self._addSpan(
				rowStart,
				rowEnd,
				textInfos.ControlField(
					role=controlTypes.Role.TABLEROW,
					**{"table-id": tableID, "table-rownumber": r},
				),
				depth=2,
			)

		tableEnd = self._textLen
		self._addSpan(
			tableStart,
			tableEnd,
			textInfos.ControlField(
				role=controlTypes.Role.TABLE,
				**{
					"table-id": tableID,
					"table-rowcount": rowCount,
					"table-columncount": colCount,
				},
			),
			depth=1,
		)

	def _processShape(self, shape):
		try:
			shapeType = shape.type
		except comtypes.COMError:
			return

		if shape.hasTable:
			self._processTable(shape)
			return

		if shape.hasTextFrame:
			beforeLen = self._textLen
			headingLevel = self._getHeadingLevel(shape)
			self._processTextFrame(shape, headingLevel=headingLevel)
			if self._textLen > beforeLen:
				return

		if shapeType == msoEmbeddedOLEObject:
			try:
				oleFormat = shape.OLEFormat
				if oleFormat.ProgID.startswith(MATHTYPE_PROGID):
					start, end = self._appendText(" ")
					self._appendNewline()
					self._addSpan(
						start,
						end,
						textInfos.ControlField(
							role=controlTypes.Role.MATH,
							oleFormat=oleFormat,
							_startOfNode=True,
						),
						depth=1,
					)
					return
			except comtypes.COMError:
				pass

		# Graphics, charts, diagrams, or shapes with Alt Text
		label = None
		try:
			label = shape.alternativeText
		except comtypes.COMError:
			pass
		if not label:
			try:
				label = shape.title
			except comtypes.COMError:
				pass

		role = msoShapeTypesToNVDARoles.get(shapeType)
		if label or role in (controlTypes.Role.GRAPHIC, controlTypes.Role.CHART, controlTypes.Role.DIAGRAM):
			displayLabel = label or shape.name
			start, end = self._appendText(displayLabel)
			self._appendNewline()
			self._addSpan(
				start,
				end,
				textInfos.ControlField(
					role=role or controlTypes.Role.GRAPHIC,
					name=displayLabel,
				),
				depth=1,
			)

	def build(self) -> SlideShowDocument:
		# Sort top-level shapes visually (top-to-bottom, left-to-right) when coordinates are available
		shapes = list(self.ppContainer.shapes)
		try:
			shapes.sort(key=lambda s: (s.top, s.left))
		except comtypes.COMError:
			pass

		for shape in walkPpShapeRange(shapes):
			self._processShape(shape)

		# Sort spans so outer containers (lower depth) come first at identical start offsets
		self._spans.sort(key=lambda s: (s.start, s.depth, -s.end))
		text = "".join(self._chunks).rstrip("\n")
		return SlideShowDocument(
			text=text,
			spans=self._spans,
			tableCells=self._tableCells,
			locations=self._locations,
			scale=self._scale,
			originX=self._originX,
			originY=self._originY,
		)


class SlideShowWindow(PaneClassDC):
	_lastSlideChangeID = None

	treeInterceptorClass = SlideShowTreeInterceptor
	notesMode = False  #: If true then speaker notes will be exposed as this object's basicText, rather than the actual slide content.

	def _get_name(self):
		if self.currentSlide:
			if self.notesMode:
				# Translators: The title of the current slide (with notes) in a running Slide Show in Microsoft PowerPoint.
				return _("Slide show notes - {slideName}").format(slideName=self.currentSlide.name)
			else:
				# Translators: The title of the current slide in a running Slide Show in Microsoft PowerPoint.
				return _("Slide show - {slideName}").format(slideName=self.currentSlide.name)
		else:
			# Translators: The title for a Slide show in Microsoft PowerPoint that has completed.
			return _("Slide Show - complete")

	value = None

	def _get_slideDocument(self) -> SlideShowDocument:
		if not self.currentSlide:
			return SlideShowDocument(text=self.name)
		ppObject = self.currentSlide.ppObject
		if self.notesMode:
			ppObject = ppObject.notesPage
		doc = SlideShowDocumentBuilder(
			ppObject,
			windowLocation=self.location,
			isNotes=self.notesMode,
		).build()
		if not doc.text:
			emptyMsg = _("No notes") if self.notesMode else _("Empty slide")
			doc = SlideShowDocument(text=emptyMsg)
		self.slideDocument = doc
		return doc

	def _get_basicText(self):
		return self.slideDocument.text

	def handleSlideChange(self):
		try:
			del self.__dict__["currentSlide"]
		except KeyError:
			pass
		curSlideChangeID = self.name
		if curSlideChangeID == self._lastSlideChangeID:
			return
		self._lastSlideChangeID = curSlideChangeID
		for cacheKey in ("basicText", "slideDocument"):
			try:
				del self.__dict__[cacheKey]
			except KeyError:
				pass
		self.reportFocus()
		self.treeInterceptor.reportNewSlide()


class AppModule(appModuleHandler.AppModule):
	scriptCategory = SCRCAT_POWERPOINT

	hasTriedPpAppSwitch = False
	_ppApplicationWindow = None
	_ppApplication = None
	_ppEApplicationConnectionPoint = None

	def isBadUIAWindow(self, hwnd):
		# PowerPoint 2013 implements UIA support for its slides etc on an mdiClass window. However its far from complete.
		# We must disable it in order to fall back to our own code.
		if winUser.getClassName(hwnd) in objectModelWindowClasses:
			return True
		return super().isBadUIAWindow(hwnd)

	def _registerCOMWithFocusJuggle(self):
		import wx  # noqa: I001
		import gui

		# Translators: A title for a dialog shown while Microsoft PowerPoint initializes
		d = wx.Dialog(None, title=_("Waiting for Powerpoint..."))
		d.CentreOnScreen()
		gui.mainFrame.prePopup()
		d.Show()
		self.hasTriedPpAppSwitch = True
		# Make sure NVDA detects and reports focus on the waiting dialog
		api.processPendingEvents()
		try:
			comtypes.client.PumpEvents(1)
		except OSError:
			log.debugWarning("Error while pumping com events", exc_info=True)
		d.Destroy()
		gui.mainFrame.postPopup()

	def _getPpObjectModelFromWindow(self, windowHandle):
		"""
		Fetches the Powerpoint object model from a given window.
		"""
		try:
			pDispatch = oleacc.AccessibleObjectFromWindow(
				windowHandle,
				winUser.OBJID_NATIVEOM,
				interface=comtypes.automation.IDispatch,
			)
			return comtypes.client.dynamic.Dispatch(pDispatch)
		except:  # noqa: E722
			log.debugWarning("Could not get MS Powerpoint object model", exc_info=True)
			return None

	_ppApplicationFromROT = None

	def _getPpObjectModelFromROT(self, useRPC=False):
		if not self._ppApplicationFromROT:
			try:
				self._ppApplicationFromROT = comHelper.getActiveObject(
					"powerPoint.application",
					dynamic=True,
					appModule=self if useRPC else None,
				)
			except:  # noqa: E722
				log.debugWarning("Could not get active object via RPC")
				return None
		try:
			pres = self._ppApplicationFromROT.activePresentation
		except (comtypes.COMError, NameError, AttributeError):
			log.debugWarning("No active presentation")
			return None
		try:
			ppSlideShowWindow = pres.slideShowWindow
		except (comtypes.COMError, NameError, AttributeError):
			log.debugWarning("Could not get slideShowWindow")
			ppSlideShowWindow = None
		isActiveSlideShow = False
		if ppSlideShowWindow:
			try:
				isActiveSlideShow = ppSlideShowWindow.active
			except comtypes.COMError:
				log.debugWarning("slideShowWindow.active", exc_info=True)
		if isActiveSlideShow:
			return ppSlideShowWindow
		try:
			window = pres.windows.item(1)
		except (comtypes.COMError, NameError, AttributeError):
			window = None
		return window

	def _fetchPpObjectModelHelper(self, windowHandle=None):
		m = None
		# Its only safe to get the object model from PowerPoint 2003 to 2010 windows.
		# In PowerPoint 2013 protected mode it causes security/stability issues
		if windowHandle and winUser.getClassName(windowHandle) == "paneClassDC":
			m = self._getPpObjectModelFromWindow(windowHandle)
		if not m:
			m = self._getPpObjectModelFromROT(useRPC=True)
		if not m:
			m = self._getPpObjectModelFromROT()
		return m

	def fetchPpObjectModel(self, windowHandle=None):
		m = self._fetchPpObjectModelHelper(windowHandle=windowHandle)
		if not m and not self.hasTriedPpAppSwitch:
			self._registerCOMWithFocusJuggle()
			m = self._fetchPpObjectModelHelper(windowHandle=windowHandle)
		if m:  # noqa: SIM102
			if windowHandle != self._ppApplicationWindow or not self._ppApplication:
				self._ppApplicationWindow = windowHandle
				self._ppApplication = m.application
				sink = ppEApplicationSink().QueryInterface(comtypes.IUnknown)
				self._ppEApplicationConnectionPoint = comtypes.client._events._AdviseConnection(
					self._ppApplication,
					EApplication,
					sink,
				)
		return m

	def chooseNVDAObjectOverlayClasses(self, obj, clsList):
		if (
			obj.windowClassName in objectModelWindowClasses
			and isinstance(obj, IAccessible)
			and not isinstance(obj, PpObject)
			and obj.event_objectID == winUser.OBJID_CLIENT
			and controlTypes.State.FOCUSED in obj.states
		):
			m = self.fetchPpObjectModel(windowHandle=obj.windowHandle)
			if not m:
				log.debugWarning("no object model")
				return
			try:
				ppActivePaneViewType = m.activePane.viewType
			except comtypes.COMError:
				ppActivePaneViewType = None
			if ppActivePaneViewType is None:
				clsList.insert(0, SlideShowWindow)
			elif ppActivePaneViewType == ppViewOutline:
				clsList.insert(0, OutlinePane)
			else:
				clsList.insert(0, DocumentWindow)
			obj.ppActivePaneViewType = ppActivePaneViewType
			obj.ppObjectModel = m
