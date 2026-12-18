# A part of NonVisual Desktop Access (NVDA)
# Copyright (C) 2026 NV Access Limited, Cyrille Bougot
# This file may be used under the terms of the GNU General Public License, version 2 or later, as modified by the NVDA license.
# For full terms and any additional permissions, see the NVDA license file: https://github.com/nvaccess/nvda/blob/master/copying.txt

"""Dialog to view, search, and copy items from NVDA's speech history."""

from __future__ import annotations

import weakref
import wx

import api
import speech.history
from gui import guiHelper, nvdaControls
from gui.contextHelp import ContextHelpMixin
from gui.dpiScalingHelper import DpiScalingHelperMixinWithoutInit

MAX_LIST_ITEM_LENGTH = 100


class SpeechHistoryDialog(
	ContextHelpMixin,
	DpiScalingHelperMixinWithoutInit,
	wx.Dialog,  # wxPython does not seem to call base class initializer, put last in MRO
):
	"""Dialog displaying speech history entries with search and copy capabilities."""

	helpId = "SpeechHistoryViewer"
	_instance: weakref.ref[SpeechHistoryDialog] | None = None

	def __new__(cls, *args, **kwargs):
		instance = cls._instance() if cls._instance is not None else None
		if instance is None:
			return super().__new__(cls, *args, **kwargs)
		return instance

	@classmethod
	def showOrFocus(cls, parent: wx.Window) -> None:
		"""Show the speech history dialog, or bring it to focus if already open."""
		instance = cls._instance() if cls._instance is not None else None
		if instance is not None:
			instance.updateHistory()
			instance.Raise()
			instance.SetFocus()
			return
		dialog = cls(parent)
		dialog.Show()
		dialog.Raise()

	@classmethod
	def isHistoryListHandle(cls, hwnd: int) -> bool:
		"""Return True if hwnd belongs to the currently open SpeechHistoryDialog's list control."""
		instance = cls._instance() if cls._instance is not None else None
		if instance is None or not instance._historyList:
			return False
		return instance._historyList.GetHandle() == hwnd

	def __init__(self, parent: wx.Window):
		if SpeechHistoryDialog._instance is not None and SpeechHistoryDialog._instance() is not None:
			return
		SpeechHistoryDialog._instance = weakref.ref(self)

		# Translators: The title of the Speech History dialog.
		title = _("Speech history")
		super().__init__(
			parent,
			title=title,
			style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER | wx.MAXIMIZE_BOX,
		)

		# Stored from newest (index 0) to oldest.
		self._history: list[speech.history.SpeechHistoryItem] = []
		self._filteredHistory: list[speech.history.SpeechHistoryItem] = []
		self._searches: dict[str, int] = {}
		self._curSearch: str = ""
		self._selection: set[int] = set()

		mainSizer = wx.BoxSizer(wx.VERTICAL)
		sHelper = guiHelper.BoxSizerHelper(self, sizer=mainSizer)

		self._searchTextField = sHelper.addLabeledControl(
			# Translators: The label for the search text field in the Speech History dialog.
			_("&Search:"),
			wx.TextCtrl,
			style=wx.TE_PROCESS_ENTER,
		)
		self._searchTextField.Bind(wx.EVT_TEXT_ENTER, self._onSearch)
		self._searchTextField.Bind(wx.EVT_KILL_FOCUS, self._onSearch)

		# Translators: The label for the speech history list in the Speech History dialog.
		entriesLabel = _("History list")
		self._historyList = nvdaControls.AutoWidthColumnListCtrl(
			parent=self,
			autoSizeColumn=1,
			style=wx.LC_REPORT | wx.LC_NO_HEADER,
		)
		sHelper.addItem(
			self._historyList,
			flag=wx.EXPAND,
			proportion=4,
		)
		# This list consists of only one column.
		# The provided column header is just a placeholder, as it is hidden due to the wx.LC_NO_HEADER style flag.
		self._historyList.InsertColumn(0, entriesLabel)
		self._historyList.Bind(wx.EVT_LIST_ITEM_SELECTED, self._onSelect)
		self._historyList.Bind(wx.EVT_LIST_ITEM_DESELECTED, self._onDeselect)

		currentItemHelper = guiHelper.BoxSizerHelper(self, sizer=wx.BoxSizer(wx.HORIZONTAL))
		self._currentTextElement = currentItemHelper.addItem(
			wx.TextCtrl(self, style=wx.TE_MULTILINE | wx.TE_READONLY),
			flag=wx.EXPAND,
			proportion=1,
		)
		self._copyButton = currentItemHelper.addItem(
			# Translators: The label for the copy button in the Speech History dialog.
			wx.Button(self, label=_("&Copy")),
			proportion=0,
		)
		self._copyButton.Bind(wx.EVT_BUTTON, self._onCopy)
		sHelper.addItem(
			currentItemHelper.sizer,
			flag=wx.EXPAND,
			proportion=1,
		)

		actionsHelper = guiHelper.ButtonHelper(wx.HORIZONTAL)
		self._clearHistoryButton = actionsHelper.addButton(
			self,
			# Translators: The label for the clear history button in the Speech History dialog.
			label=_("C&lear history"),
		)
		self._clearHistoryButton.Bind(wx.EVT_BUTTON, self._onClear)
		self._refreshButton = actionsHelper.addButton(
			self,
			# Translators: The label for the refresh history button in the Speech History dialog.
			label=_("&Refresh"),
		)
		self._refreshButton.Bind(wx.EVT_BUTTON, self._onRefresh)
		sHelper.addItem(actionsHelper.sizer)

		sHelper.addDialogDismissButtons(self.CreateButtonSizer(wx.CLOSE))
		self.Bind(wx.EVT_BUTTON, lambda evt: self.Close(), id=wx.ID_CLOSE)
		self.Bind(wx.EVT_CLOSE, self._onClose)
		self.EscapeId = wx.ID_CLOSE

		self.SetSizer(mainSizer)
		mainSizer.Fit(self)
		self.updateHistory()

		self.SetMinSize(mainSizer.GetMinSize())
		# Historical initial size, result of self._historyList being (550, 350).
		# Setting an initial size on self._historyList by passing a size argument when
		# creating the control would also set its minimum size and thus block the dialog from being shrunk.
		self.SetSize(self.scaleSize((763, 509)))
		self.CentreOnScreen()
		self._historyList.SetFocus()

	def _getInitialSelectionIndex(self) -> int:
		"""Return the index in _filteredHistory matching the currently reviewed item, or 0."""
		buffer = speech.history.speechHistoryBuffer
		if buffer is None:
			return 0
		try:
			currentItem = buffer.currentReviewItem()
		except LookupError:
			return 0
		for idx, item in enumerate(self._filteredHistory):
			if item is currentItem:
				return idx
		return 0

	def updateHistory(self) -> None:
		self._selection.clear()
		self._searches.clear()
		buffer = speech.history.speechHistoryBuffer
		self._history = list(reversed(buffer.items)) if buffer is not None else []
		self._doSearch(self._curSearch)

	def _doSearch(self, text: str = "") -> None:
		self._selection.clear()
		if not text:
			self._filteredHistory = list(self._history)
		else:
			self._filteredHistory = [item for item in self._history if text in item.text.lower()]
		self._historyList.DeleteAllItems()
		self._currentTextElement.SetValue("")
		for item in self._filteredHistory:
			preview = " ".join(item.text.splitlines())[:MAX_LIST_ITEM_LENGTH]
			self._historyList.Append((preview,))
		if self._filteredHistory:
			defaultIndex = self._getInitialSelectionIndex()
			index = min(self._searches.get(text, defaultIndex), len(self._filteredHistory) - 1)
			self._historyList.Select(index, on=1)
			self._historyList.SetItemState(index, wx.LIST_STATE_FOCUSED, wx.LIST_STATE_FOCUSED)
			self._historyList.EnsureVisible(index)

	def _updateSelectionText(self) -> None:
		# _filteredHistory is ordered newest -> oldest; reverse sorted indices to display oldest -> newest.
		selectedText = "\n".join(
			self._filteredHistory[i].text for i in sorted(self._selection, reverse=True)
		)
		self._currentTextElement.SetValue(selectedText)

	def _onSearch(self, evt: wx.Event) -> None:
		query = self._searchTextField.GetValue().lower()
		if query != self._curSearch:
			index = self._historyList.GetFocusedItem()
			if index < 0:
				index = 0
			self._searches[self._curSearch] = index
			self._curSearch = query
			self._doSearch(query)
		evt.Skip()

	def _onSelect(self, evt: wx.ListEvent) -> None:
		self._selection.add(evt.GetIndex())
		self._updateSelectionText()

	def _onDeselect(self, evt: wx.ListEvent) -> None:
		self._selection.discard(evt.GetIndex())
		self._updateSelectionText()

	def _onCopy(self, evt: wx.CommandEvent) -> None:
		text = self._currentTextElement.GetValue()
		if text:
			api.copyToClip(text, notify=True)

	def _onClear(self, evt: wx.CommandEvent) -> None:
		if speech.history.speechHistoryBuffer is not None:
			speech.history.speechHistoryBuffer.clear(reportConfirmation=True)
		self._searches.clear()
		self.Close()

	def _onRefresh(self, evt: wx.CommandEvent) -> None:
		self.updateHistory()

	def _onClose(self, evt: wx.CloseEvent) -> None:
		self.DestroyChildren()
		self.Destroy()
