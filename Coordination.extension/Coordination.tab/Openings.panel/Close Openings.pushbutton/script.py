# -*- coding: utf-8 -*-
"""Close Openings: a floating list of the new openings that are close to each other or to existing ones.
Double-click a row: the CLASH Navigator 3D view frames that place (section box) and the openings are selected,
as in Clash Navigator. Nothing in the model changes except that view."""
__persistentengine__ = True

from Autodesk.Revit.DB import RevitLinkInstance, FilteredElementCollector
from Autodesk.Revit.UI import IExternalEventHandler, ExternalEvent
from pyrevit import revit, forms

from coordination import openings_fill, openings_gap
from coordination.clash import core as gc

XAML = u"""
<Window xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation"
        xmlns:x="http://schemas.microsoft.com/winfx/2006/xaml"
        Title="Близькі отвори" Topmost="True" WindowStyle="ToolWindow" Width="720" Height="460"
        ShowInTaskbar="False" WindowStartupLocation="Manual" Left="200" Top="200">
  <DockPanel Margin="6">
    <TextBlock x:Name="status" DockPanel.Dock="Bottom" Margin="2,4" TextWrapping="Wrap"
               Text="Подвійний клік по рядку — показати місце."/>
    <ListBox x:Name="places" MouseDoubleClick="on_open" FontSize="13"/>
  </DockPanel>
</Window>
"""


class Handler(IExternalEventHandler):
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
        return u"Close openings"


def show_place(entry, link_ids):
    def run(uidoc):
        results = gc.load_results() or {}
        previous = list(results.get("highlighted", []))
        shown = gc.show_clash(uidoc, entry, previous, link_ids)
        if results.get("document") == uidoc.Document.Title:
            results["highlighted"] = shown   # so the navigator clears these colours on its next step
            gc.save_results(results)
        return u"{}, {}".format(entry["level"], entry["text"])
    return run


class CloseList(forms.WPFWindow):
    def __init__(self, entries, link_ids):
        forms.WPFWindow.__init__(self, XAML, literal_string=True)
        self.entries = entries
        self.link_ids = link_ids
        for number, entry in enumerate(entries, 1):
            self.places.Items.Add(u"{}. {}  —  {}".format(number, entry["level"], entry["text"]))
        self.handler = Handler()
        self.handler.window = self
        self.event = ExternalEvent.Create(self.handler)

    def on_open(self, sender, args):
        index = self.places.SelectedIndex
        if index < 0:
            return
        text = self.places.Items[index]
        if not text.startswith(u"✓ "):
            self.places.Items[index] = u"✓ " + text   # seen
            self.places.SelectedIndex = index
        self.handler.action = show_place(self.entries[index], self.link_ids)
        self.status.Text = u"..."
        self.event.Raise()


doc = revit.doc
path, data = openings_fill.latest_report(doc)
if data is None:
    forms.alert(u"Немає звіту з поставленими отворами. Спершу «Поставити бракуючі».", exitscript=True)
entries = openings_fill.close_places(doc, data)
if not entries:
    forms.alert(u"Немає отворів ближче {:.0f} мм.".format(openings_gap.settings()["close_gap_mm"]), exitscript=True)
names = [data["settings"]["structure_link"]] + list(data["settings"]["opening_links"])
link_ids = [gc.id_int(l.Id) for l in FilteredElementCollector(doc).OfClass(RevitLinkInstance)
            if l.GetLinkDocument() is not None and any(n in l.GetLinkDocument().Title for n in names)]
CloseList(entries, link_ids).show()
