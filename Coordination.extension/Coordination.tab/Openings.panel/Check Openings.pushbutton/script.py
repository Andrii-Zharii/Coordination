# -*- coding: utf-8 -*-
"""Check Openings: missing, empty, duplicate and too small openings of one floor, against a chosen structural link.
First a window with the choices, then a floating list. Double-click a row: the CLASH Navigator 3D view frames
that place and the elements are selected. Nothing else in the model changes."""
__persistentengine__ = True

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
    <TextBlock Text="Поверх: від рівня — до рівня" FontWeight="Bold"/>
    <UniformGrid Columns="2" Margin="0,4,0,2">
      <ComboBox x:Name="level_from" Margin="0,0,4,0"/>
      <ComboBox x:Name="level_to" Margin="4,0,0,0"/>
    </UniformGrid>
    <TextBlock TextWrapping="Wrap" Foreground="Gray" Margin="0,0,0,10"
               Text="Плита під рівнем «від» входить у перевірку, плита під рівнем «до» — ні."/>
    <TextBlock Text="Що перевіряти" FontWeight="Bold"/>
    <WrapPanel x:Name="categories" Margin="0,4,0,10"/>
    <TextBlock Text="Мережі яких лінків враховувати" FontWeight="Bold"/>
    <TextBlock TextWrapping="Wrap" Foreground="Gray"
               Text="Отвір порожній, якщо через нього не проходить нічого ні в моделі, ні в цих лінках."/>
    <StackPanel x:Name="networks" Margin="0,4,0,12"/>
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
        for name in names:
            self.level_from.Items.Add(name)
            self.level_to.Items.Add(name)
        first = last.get("from_level")
        if first not in names:   # the level of the open plan
            level = getattr(doc.ActiveView, "GenLevel", None)
            first = level.Name if level is not None and level.Name in names else names[0]
        self.level_from.SelectedIndex = names.index(first)
        if last.get("to_level") in names:
            self.level_to.SelectedIndex = names.index(last["to_level"])
        else:
            self.level_to.SelectedIndex = self.next_floor(names.index(first))
        self.level_from.SelectionChanged += self.on_from
        self.category_boxes = [self.add_box(self.categories, title, title in last.get("categories", [])
                                            if last else on) for title, _, on in oc.CATEGORIES]
        self.link_boxes = [self.add_box(self.networks, gc.link_display_name(l), gc.id_int(l.Id) in
                                        last.get("network_links", []) if last else oc.has_networks(l)) for l in self.links]

    def add_box(self, panel, text, checked):
        box = CheckBox()
        box.Content = text.replace(u"_", u"__")   # a single _ would become a keyboard shortcut
        box.IsChecked = checked
        box.Margin = Thickness(0, 2, 14, 2)
        panel.Children.Add(box)
        return box

    def next_floor(self, index):
        """The next level at least 2.5 m higher (levels between floors are skipped)."""
        for i in range(index + 1, len(self.levels)):
            if self.levels[i][0] - self.levels[index][0] >= gc.to_ft(2500):
                return i
        return len(self.levels) - 1

    def on_from(self, sender, args):
        self.level_to.SelectedIndex = self.next_floor(self.level_from.SelectedIndex)

    def on_run(self, sender, args):
        categories = [c[0] for c, box in zip(oc.CATEGORIES, self.category_boxes) if box.IsChecked]
        a, b = self.level_from.SelectedIndex, self.level_to.SelectedIndex
        if self.structure.SelectedIndex < 0 or not categories or self.levels[b][0] <= self.levels[a][0]:
            forms.alert(u"Оберіть лінк конструкцій, хоча б одну категорію і рівень «до», вищий за рівень «від».")
            return
        self.choices = {
            "structure_link": gc.id_int(self.links[self.structure.SelectedIndex].Id),
            "from_level": self.levels[a][1], "to_level": self.levels[b][1], "categories": categories,
            "network_links": [gc.id_int(l.Id) for l, box in zip(self.links, self.link_boxes) if box.IsChecked]}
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
        self.link_ids = [data["choices"]["structure_link"]] + list(data["choices"]["network_links"])
        text = (u"{}, {} — {}. Отворів перевірено: {}, проходів крізь бетон без вирізу: {}, елементів конструкцій: {}. "
                u"Мережі: {}.").format(
            data["structure"], data["choices"]["from_level"], data["choices"]["to_level"], data["openings"],
            data["crossings"], data["structure_elements"], u", ".join(data["networks"]))
        if data["links_not_loaded"]:
            text += u" НЕ завантажені лінки: {}.".format(u", ".join(data["links_not_loaded"]))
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
            tab.Header = u"{} ({})".format(title, len(data[kind]))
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
