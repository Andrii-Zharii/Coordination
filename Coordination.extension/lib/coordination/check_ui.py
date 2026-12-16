# -*- coding: utf-8 -*-
"""The windows shared by the check buttons (Clash in Zone, Check Openings), so they look and work the same.

ChoiceWindow - one window with all the choices, built of the same blocks: drop-down, check boxes, text field.
ResultWindow - a floating list with tabs; double-click a row to show its place in the CLASH Navigator 3D view;
               a tab may have its own button that works on the selected rows (Tool).
Change the look here and it changes in every button.
"""
import re

import clr
clr.AddReference("PresentationFramework")   # System.Windows below is not loaded in a fresh engine
clr.AddReference("PresentationCore")
clr.AddReference("WindowsBase")
from Autodesk.Revit.UI import IExternalEventHandler, ExternalEvent
from System.Windows import FontWeights, HorizontalAlignment, SystemParameters, TextWrapping, Thickness, Visibility
from System.Windows.Controls import (Button, CheckBox, ComboBox, Dock, DockPanel, ListBox, Orientation,
                                     ScrollBarVisibility, ScrollViewer, SelectionMode, StackPanel, TabItem, TextBlock,
                                     TextBox, WrapPanel)
from System.Windows.Media import Brushes
from pyrevit import forms

from coordination.clash import core as gc

CHOICE_XAML = u"""
<Window xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation"
        xmlns:x="http://schemas.microsoft.com/winfx/2006/xaml"
        Width="680" SizeToContent="Height" ResizeMode="NoResize"
        ShowInTaskbar="False" WindowStartupLocation="CenterScreen">
  <DockPanel Margin="14">
    <Button DockPanel.Dock="Bottom" Content="Перевірити" Height="30" Margin="0,8,0,0" IsDefault="True" Click="on_run"/>
    <Button x:Name="reopen" DockPanel.Dock="Bottom" Height="26" Margin="0,8,0,0" Visibility="Collapsed" Click="on_reopen"/>
    <TextBlock x:Name="error" DockPanel.Dock="Bottom" Foreground="Firebrick" TextWrapping="Wrap"/>
    <ScrollViewer VerticalScrollBarVisibility="Auto">
      <StackPanel x:Name="body"/>
    </ScrollViewer>
  </DockPanel>
</Window>
"""

RESULT_XAML = u"""
<Window xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation"
        xmlns:x="http://schemas.microsoft.com/winfx/2006/xaml"
        Topmost="True" WindowStyle="ToolWindow" Width="1080" Height="540"
        ShowInTaskbar="False" WindowStartupLocation="Manual" Left="200" Top="200">
  <DockPanel Margin="6">
    <TextBlock x:Name="info" DockPanel.Dock="Top" Margin="2,2,2,6" TextWrapping="Wrap"/>
    <TextBlock x:Name="status" DockPanel.Dock="Bottom" Margin="2,4" TextWrapping="Wrap"
               Text="Подвійний клік по рядку — показати місце в 3D."/>
    <TabControl x:Name="tabs"/>
  </DockPanel>
</Window>
"""


def _label(text):
    return text.replace(u"_", u"__")   # a single _ would become a keyboard shortcut


def _row(text):
    """Keeps the order of a row with Hebrew in it: without the mark, a number after Hebrew jumps before it."""
    return re.sub(u"([\u0590-\u05ff]+(?: +[\u0590-\u05ff]+)*)", u"\\1\u200e", text)


def _bare(text):
    """A row without the signs put before it."""
    return text.lstrip(u"✓✚ ")


class Block(object):
    """One block of the choice window: a bold title, the control, a grey hint."""

    def __init__(self, window, title, control, hint):
        self.panel = StackPanel()
        self.panel.Margin = Thickness(0, 0, 0, 10)
        head = TextBlock()
        head.Text = title
        head.FontWeight = FontWeights.Bold
        self.panel.Children.Add(head)
        control.Margin = Thickness(0, 4, 0, 2)
        self.panel.Children.Add(control)
        if hint:
            note = TextBlock()
            note.Text = hint
            note.TextWrapping = TextWrapping.Wrap
            note.Foreground = Brushes.Gray
            self.panel.Children.Add(note)
        window.body.Children.Add(self.panel)

    def show(self, visible):
        self.panel.Visibility = Visibility.Visible if visible else Visibility.Collapsed


class Choice(Block):
    """Drop-down. items: [(key, text)]."""

    def __init__(self, window, title, items, key=None, hint=None, changed=None):
        self.box = ComboBox()
        self.keys = [k for k, _ in items]
        for _, text in items:
            self.box.Items.Add(_row(text))
        if key in self.keys:
            self.box.SelectedIndex = self.keys.index(key)
        Block.__init__(self, window, title, self.box, hint)
        if changed is not None:
            self.box.SelectionChanged += lambda sender, args: changed()

    @property
    def key(self):
        return self.keys[self.box.SelectedIndex] if self.box.SelectedIndex >= 0 else None


class Checks(Block):
    """Check boxes. items: [(key, text, checked)]. A long set scrolls inside its block."""

    def __init__(self, window, title, items, hint=None, changed=None):
        self.changed = changed
        self.wrap = WrapPanel()
        scroll = ScrollViewer()
        scroll.VerticalScrollBarVisibility = ScrollBarVisibility.Auto
        scroll.MaxHeight = 120
        scroll.Content = self.wrap
        self.set_items(items)
        Block.__init__(self, window, title, scroll, hint)

    def set_items(self, items):
        self.wrap.Children.Clear()
        self.boxes = []
        for key, text, checked in items:
            box = CheckBox()
            box.Content = _label(text)
            box.IsChecked = bool(checked)
            box.Margin = Thickness(0, 2, 14, 2)
            if self.changed is not None:
                box.Click += lambda sender, args: self.changed()
            self.wrap.Children.Add(box)
            self.boxes.append((key, box))

    def set_texts(self, texts):
        """texts: {key: text} - new texts, the ticks stay."""
        for key, box in self.boxes:
            box.Content = _label(texts[key])

    @property
    def keys(self):
        return [key for key, box in self.boxes if box.IsChecked]


class Field(Block):
    """Text field."""

    def __init__(self, window, title, text, hint=None):
        self.box = TextBox()
        self.box.Text = u"%s" % text
        self.box.Padding = Thickness(2)
        Block.__init__(self, window, title, self.box, hint)

    def numbers(self, count):
        """The numbers typed in the field, or None when there are not exactly count of them."""
        try:
            values = [float(v.replace(u",", u".")) for v in (self.box.Text or u"").split()]
        except ValueError:
            return None
        return values if len(values) == count else None


class ChoiceWindow(forms.WPFWindow):
    """check: a function that returns the text of what is wrong with the choices, or None."""

    def __init__(self, title):
        forms.WPFWindow.__init__(self, CHOICE_XAML, literal_string=True)
        self.Title = title
        self.MaxHeight = SystemParameters.WorkArea.Height - 20   # a long window scrolls instead of leaving the screen
        self.check = None
        self.accepted = False
        self.reopened = False

    def offer_reopen(self, text):
        """Shows a second button: the list of the last check, without checking again."""
        self.reopen.Content = text
        self.reopen.Visibility = Visibility.Visible

    def on_reopen(self, sender, args):
        self.reopened = True
        self.Close()

    def on_run(self, sender, args):
        problem = self.check() if self.check is not None else None
        if problem:
            self.error.Text = problem
            return
        self.accepted = True
        self.Close()

    def ask(self):
        self.ShowDialog()
        return self.accepted


class _Handler(IExternalEventHandler):
    """Runs what was clicked in the list inside Revit's API context."""

    def __init__(self):
        self.action = None
        self.window = None

    def Execute(self, uiapp):
        action, self.action = self.action, None
        if action is None or self.window is None:
            return
        try:
            self.window.status.Text = action(uiapp.ActiveUIDocument)
        except Exception as error:
            self.window.status.Text = u"Помилка: {}".format(error)

    def GetName(self):
        return u"Coordination check list"


class Tool(object):
    """A button under the list of one tab that works on the selected rows. Several of them: the first is bold.
    run(uidoc, [row numbers from 0]) -> (status text, {row number: sign to put before the row})."""

    def __init__(self, title, run):
        self.title = title
        self.run = run


class ResultWindow(forms.WPFWindow):
    """tabs: [(title, [(text of the row, action)], [Tool])]; action(uidoc) shows the place and returns the
    status text. Needs __persistentengine__ = True in the script of the button."""

    def __init__(self, title, info, tabs):
        forms.WPFWindow.__init__(self, RESULT_XAML, literal_string=True)
        self.Title = title
        self.info.Text = info
        self.seen = set()
        self.fill(tabs)
        self.handler = _Handler()
        self.handler.window = self
        self.event = ExternalEvent.Create(self.handler)

    def fill(self, tabs):
        """Builds the tabs; again after rows moved to another tab. The open tab and the place in its list stay."""
        tab_index, row_index = max(self.tabs.SelectedIndex, 0), -1
        if self.tabs.Items.Count:
            row_index = self.lists[tab_index].SelectedIndex
        self.tabs.Items.Clear()
        self.actions = []
        self.lists = []
        for number, (header, rows, tools) in enumerate(tabs):
            box = ListBox()
            box.FontSize = 13
            box.Tag = number
            for text, _ in rows:
                text = _row(text)
                box.Items.Add(u"✓ " + text if _bare(text) in self.seen else text)
            box.MouseDoubleClick += self.on_open
            buttons = StackPanel()
            buttons.Orientation = Orientation.Horizontal
            buttons.HorizontalAlignment = HorizontalAlignment.Left
            DockPanel.SetDock(buttons, Dock.Bottom)
            self._button(buttons, u"Показати", box, self.on_open)
            self._button(buttons, u"Наступний ▶", box, self.on_next)
            for place, tool in enumerate(tools):
                box.SelectionMode = SelectionMode.Extended   # several rows with Ctrl / Shift
                button = self._button(buttons, tool.title, box, self._runner(tool, box))
                if place == 0:
                    button.FontWeight = FontWeights.Bold
            panel = DockPanel()
            panel.Children.Add(buttons)
            panel.Children.Add(box)
            tab = TabItem()
            tab.Header = header
            tab.Content = panel
            self.tabs.Items.Add(tab)
            self.lists.append(box)
            self.actions.append([action for _, action in rows])
        self.tabs.SelectedIndex = min(tab_index, len(tabs) - 1)
        box = self.lists[self.tabs.SelectedIndex]
        if 0 <= row_index and box.Items.Count:
            box.SelectedIndex = min(row_index, box.Items.Count - 1)
            box.ScrollIntoView(box.SelectedItem)

    def _button(self, panel, title, box, click):
        button = Button()
        button.Content = title
        button.Tag = box.Tag
        button.Padding = Thickness(10, 4, 10, 4)
        button.Margin = Thickness(0, 6, 6, 2)
        button.Click += click
        panel.Children.Add(button)
        return button

    def _runner(self, tool, box):
        def click(sender, args):
            rows = sorted(box.Items.IndexOf(item) for item in box.SelectedItems)
            if not rows:
                self.status.Text = u"Спершу виберіть рядок у списку."
                return

            def action(uidoc):
                text, signs = tool.run(uidoc, rows)
                for index, sign in signs.items():
                    self.mark(box, index, sign)
                return text
            self._start(action)
        return click

    def _start(self, action):
        self.handler.action = action
        self.status.Text = u"..."
        self.event.Raise()

    def mark(self, box, index, sign):
        """Puts a sign before the row: seen, opening placed."""
        text = box.Items[index]
        if text.startswith(sign):
            return
        selected = box.SelectedItems.Contains(text) if box.SelectionMode == SelectionMode.Extended else \
            box.SelectedIndex == index
        box.Items[index] = sign + text
        if selected and box.SelectionMode == SelectionMode.Extended:
            box.SelectedItems.Add(box.Items[index])
        elif selected:
            box.SelectedIndex = index

    def on_open(self, sender, args):
        box = self.lists[sender.Tag]
        index = box.SelectedIndex
        if index < 0:
            self.status.Text = u"Спершу виберіть рядок у списку."
            return
        self.seen.add(_bare(box.Items[index]))
        if u"✓ " not in box.Items[index]:
            self.mark(box, index, u"✓ ")   # seen
        self._start(self.actions[sender.Tag][index])

    def on_next(self, sender, args):
        box = self.lists[sender.Tag]
        index = max([box.Items.IndexOf(item) for item in box.SelectedItems] + [box.SelectedIndex]) + 1 \
            if box.SelectionMode == SelectionMode.Extended else box.SelectedIndex + 1
        if index >= box.Items.Count:
            self.status.Text = u"Це останній рядок."
            return
        box.SelectedIndex = index
        box.ScrollIntoView(box.Items[index])
        self.on_open(sender, args)


def show_place(title, entry, text, link_ids):
    """Action of a row that is not in the clash navigator: frames the place in the CLASH Navigator 3D view."""
    def run(uidoc):
        if uidoc.Document.Title != title:
            return u"Цей список для моделі {}. Зробіть її активною.".format(title)
        results = gc.load_results() or {}
        shown = gc.show_clash(uidoc, entry, list(results.get("highlighted", [])), link_ids)
        if results.get("document") == uidoc.Document.Title:
            results["highlighted"] = shown   # so the navigator clears these colours on its next step
            gc.save_results(results)
        return text
    return run


def show_group(title, created, index, member=None):
    """Action of a row of Clash in Zone: the same step as List / Next / Previous of the navigator."""
    def run(uidoc):
        results = gc.load_results() or {}
        if results.get("document") != title or results.get("created") != created:
            return u"Після цього списку була інша перевірка. Запустіть «Clash in Zone» ще раз."
        header, text = gc.navigate(uidoc, index=index, member=member)
        return u"{}\n{}".format(header, text)
    return run
