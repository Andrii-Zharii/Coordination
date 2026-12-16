# -*- coding: utf-8 -*-
"""Check Openings: missing, empty, duplicate and too small openings of one floor, against a chosen structural link.
First a window with the choices, then a floating list. Double-click a row: the CLASH Navigator 3D view frames
that place and the elements are selected. Nothing else in the model changes."""
__persistentengine__ = True

import clr
clr.AddReference("PresentationFramework")   # System.Windows below is not loaded in a fresh engine
clr.AddReference("PresentationCore")
clr.AddReference("WindowsBase")
from Autodesk.Revit.UI import IExternalEventHandler, ExternalEvent
from System.Windows import Thickness
from System.Windows.Controls import CheckBox, ListBox, TabItem
from pyrevit import revit, forms

from coordination import openings_check as oc
from coordination.clash import core as gc
from coordination.inventory import Levels

SETUP = u"""
<Window xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation"
        xmlns:x="http://schemas.microsoft.com/winfx/2006/xaml"
        Title="Check Openings" Width="460" SizeToContent="Height" ResizeMode="NoResize"
        ShowInTaskbar="False" WindowStartupLocation="CenterScreen">
  <StackPanel Margin="14">
    <TextBlock Text="Лінк конструкцій" FontWeight="Bold"/>
    <ComboBox x:Name="structure" Margin="0,4,0,10"/>
    <TextBlock Text="Рівень (Schedule Level отворів)" FontWeight="Bold"/>
    <ComboBox x:Name="level" Margin="0,4,0,2"/>
    <TextBlock TextWrapping="Wrap" Foreground="Gray" Margin="0,0,0,10"
               Text="Місця без отвору шукаю в конструкціях лінка, які мають цей рівень базовим."/>
    <TextBlock Text="Конструкції (з лінка)" FontWeight="Bold"/>
    <WrapPanel x:Name="categories" Margin="0,4,0,10"/>
    <TextBlock Text="Мережі (з цієї моделі)" FontWeight="Bold"/>
    <WrapPanel x:Name="networks" Margin="0,4,0,10"/>
    <TextBlock Text="Воркcети отворів (отворів на рівні)" FontWeight="Bold"/>
    <WrapPanel x:Name="worksets" Margin="0,4,0,2"/>
    <TextBlock TextWrapping="Wrap" Foreground="Gray" Margin="0,0,0,10"
               Text="Рахую лише отвори позначених воркcетів. Якщо отвір є, але на іншому воркcеті, місце буде у списку «Бракує отвору» з його ID."/>
    <TextBlock TextWrapping="Wrap" Foreground="Gray" Margin="0,0,0,12"
               Text="Перетини шукає та сама логіка, що й Clash in Zone, разом зі списком «Не колізія»."/>
    <Button Content="Перевірити" Height="30" IsDefault="True" Click="on_run"/>
  </StackPanel>
</Window>
"""

RESULT = u"""
<Window xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation"
        xmlns:x="http://schemas.microsoft.com/winfx/2006/xaml"
        Title="Check Openings" Topmost="True" WindowStyle="ToolWindow" Width="900" Height="520"
        ShowInTaskbar="False" WindowStartupLocation="Manual" Left="200" Top="200">
  <DockPanel Margin="6">
    <TextBlock x:Name="info" DockPanel.Dock="Top" Margin="2,2,2,6" TextWrapping="Wrap"/>
    <TextBlock x:Name="status" DockPanel.Dock="Bottom" Margin="2,4" TextWrapping="Wrap"
               Text="Подвійний клік по рядку — показати місце. У дужках [ ] — ID елементів."/>
    <TabControl x:Name="tabs"/>
  </DockPanel>
</Window>
"""


class Setup(forms.WPFWindow):
    def __init__(self, doc):
        forms.WPFWindow.__init__(self, SETUP, literal_string=True)
        self.choices = None
        self.links = gc.loaded_links(doc)
        self.levels = Levels(doc).items
        last = oc.load_choices(doc.Title)
        ids = [gc.id_int(l.Id) for l in self.links]
        for link in self.links:
            self.structure.Items.Add(gc.link_display_name(link))
        if last.get("structure_link") in ids:
            self.structure.SelectedIndex = ids.index(last["structure_link"])
        names = [n for e, n in self.levels]
        self.counts = oc.count_openings(doc)
        for name in names:
            total = sum(n for (_, level), n in self.counts.items() if level == name)
            self.level.Items.Add(u"{}   ({} отв.)".format(name, total))
        first = last.get("level")
        if first not in names:   # the level of the open plan
            level = getattr(doc.ActiveView, "GenLevel", None)
            first = level.Name if level is not None and level.Name in names else names[0]
        self.level.SelectedIndex = names.index(first)
        self.category_boxes = [self.add_box(self.categories, title, title in last.get("categories", [])
                                            if last else on) for title, _, on in oc.CATEGORIES]
        self.network_boxes = [self.add_box(self.networks, title, title in last.get("networks", [title]))
                              for title, _ in oc.NETWORKS]
        self.workset_names = sorted(set(workset for workset, _ in self.counts))
        chosen = last.get("worksets", self.workset_names)
        self.workset_boxes = [self.add_box(self.worksets, name, name in chosen) for name in self.workset_names]
        self.show_counts(None, None)
        self.level.SelectionChanged += self.show_counts

    def add_box(self, panel, text, checked):
        box = CheckBox()
        box.Content = text.replace(u"_", u"__")   # a single _ would become a keyboard shortcut
        box.IsChecked = checked
        box.Margin = Thickness(0, 2, 14, 2)
        panel.Children.Add(box)
        return box

    def show_counts(self, sender, args):
        """Number of openings of the chosen level next to every workset."""
        level = self.levels[self.level.SelectedIndex][1]
        for name, box in zip(self.workset_names, self.workset_boxes):
            box.Content = u"{} ({})".format(name.replace(u"_", u"__"), self.counts.get((name, level), 0))

    def on_run(self, sender, args):
        categories = [c[0] for c, box in zip(oc.CATEGORIES, self.category_boxes) if box.IsChecked]
        networks = [n[0] for n, box in zip(oc.NETWORKS, self.network_boxes) if box.IsChecked]
        worksets = [name for name, box in zip(self.workset_names, self.workset_boxes) if box.IsChecked]
        if self.structure.SelectedIndex < 0 or not categories or not networks or not worksets:
            forms.alert(u"Оберіть лінк конструкцій, хоча б одну категорію конструкцій і мереж та хоча б один воркcет отворів.")
            return
        self.choices = {
            "structure_link": gc.id_int(self.links[self.structure.SelectedIndex].Id),
            "level": self.levels[self.level.SelectedIndex][1], "categories": categories,
            "networks": networks, "worksets": worksets}
        self.Close()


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
        return u"Check openings"


def show_place(title, entry, text, link_ids):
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


class ResultList(forms.WPFWindow):
    def __init__(self, data, path):
        forms.WPFWindow.__init__(self, RESULT, literal_string=True)
        self.title = data["model"]
        self.link_ids = [data["choices"]["structure_link"]]
        worksets = u", ".join(u"{} {}".format(k, v) for k, v in sorted(data["openings_by_workset"].items()))
        text = u"{}, рівень {}. Отворів зі Schedule Level {}: {} ({}). Мережі: цієї моделі.".format(
            data["structure"], data["choices"]["level"], data["choices"]["level"], data["openings"], worksets)
        if not data["level_in_link"]:
            text += u" У лінку НЕМАЄ рівня на цій висоті: місця без отвору не знайдено."
        text += u" Воркcети отворів: {}.".format(u", ".join(data["choices"]["worksets"]))
        self.info.Text = text + u"\nЗвіт: {}".format(path)
        self.rows = {}
        for kind, title in oc.KINDS:
            box = ListBox()
            box.FontSize = 13
            box.Tag = kind
            for number, row in enumerate(data[kind], 1):
                box.Items.Add(u"{}. {}".format(number, oc.row_text(kind, row)))
            box.MouseDoubleClick += self.on_open
            tab = TabItem()
            through = len([row for row in data[kind] if row.get("kind", u"through") == u"through"])
            rest = u" + {} у кінці списку".format(len(data[kind]) - through) if through < len(data[kind]) else u""
            tab.Header = u"{} ({}{})".format(title, through, rest)
            tab.Content = box
            self.tabs.Items.Add(tab)
            self.rows[kind] = data[kind]
        self.handler = Handler()
        self.handler.window = self
        self.event = ExternalEvent.Create(self.handler)

    def on_open(self, sender, args):
        index = sender.SelectedIndex
        if index < 0:
            return
        text = sender.Items[index]
        if not text.startswith(u"✓ "):
            sender.Items[index] = u"✓ " + text   # seen
            sender.SelectedIndex = index
        self.handler.action = show_place(self.title, oc.entry(self.rows[sender.Tag][index]), text, self.link_ids)
        self.status.Text = u"..."
        self.event.Raise()


doc = revit.doc
setup = Setup(doc)
setup.ShowDialog()
if setup.choices:
    oc.save_choices(doc.Title, setup.choices)
    with forms.ProgressBar(title=u"Check Openings", cancellable=False) as bar:
        def progress(text, value, count):
            bar.title = u"Check Openings — {}: {} з {}".format(text, value, count)
            bar.update_progress(value, count)
        data = oc.build(doc, setup.choices, progress)
    ResultList(data, oc.save(data)).show()
