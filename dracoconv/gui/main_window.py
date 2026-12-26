"""Fenêtre principale : cinq étapes, changement de langue sans redémarrage."""
from __future__ import annotations

import sys
from pathlib import Path
from time import monotonic

from PySide6.QtCore import QEvent, QFileInfo, QObject, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QAction, QActionGroup, QDesktopServices
from PySide6.QtWidgets import (
    QFrame, QLabel,
    QApplication, QFileIconProvider, QHBoxLayout, QListWidget, QMainWindow, QMessageBox, QPushButton, QScrollArea, QSizePolicy, QStackedWidget, QStyle,
    QSystemTrayIcon, QVBoxLayout, QWidget,
)

from ..config import load_prefs, save_prefs
from ..polyvault_bridge import find_polyvault_entrypoint, open_in_polyvault, probe_polyvault_status
from .taskbar import ERROR, NO_PROGRESS, NORMAL, PAUSED, TaskbarProgress
from .summary_bar import SummaryBar
from .theme import THEMES, apply_theme, badge, brand_pixmap, is_dark, pad_spin_boxes, status_color
from ..i18n import format_size, get_language, set_language, tr
from .pages.convert import ConvertPage
from .pages.journal import JournalPage
from .pages.projection import ProjectionPage
from .pages.settings import CommandContext, SettingsPage
from .pages.source import SourcePage
from .state import AppState

class _UpdateNotice(QObject):
    """Vérification en arrière-plan ; le signal found arrive sur le fil de l'interface."""

    found = Signal(str)

    def start(self) -> None:
        import threading

        from .. import updates

        def run() -> None:
            version = updates.newer_version()
            if version:
                self.found.emit(version)

        threading.Thread(target=run, daemon=True).start()


class _PolyVaultProbe(QObject):
    """Vérifie en arrière-plan si PolyVault 3D Studio est installé et actif."""

    probed = Signal(dict)

    def start(self) -> None:
        import threading

        def run() -> None:
            self.probed.emit(probe_polyvault_status())

        threading.Thread(target=run, daemon=True).start()


#: L'Explorateur lance un processus par fichier sélectionné : ce qui arrive à moins de ce délai du chemin
#: précédent fait partie de la même sélection et s'y ajoute, au lieu de la remplacer.
_SAME_SELECTION_S = 3.0
_STEPS = ("source", "settings", "projection", "convert", "journal")
_BADGE_SIGNS = {"done": "✓", "action": "!", "running": "…", "error": "×"}  # sinon le numéro de l'étape
_LANGUAGE_NAMES = {"fr": "Français", "en": "English"}


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self._last_batch: dict | None = None  # résumé du dernier lot de cette session
        self._batch_result_shown = False  # la barre des tâches montre un échec ou une pause
        self._last_opened: tuple[float, str] | None = None  # (instant, sens) de la dernière ouverture
        self._queued: list[tuple[list[Path], str, bool]] = []  # ouvertures demandées pendant un lot
        # Avant de créer les étapes : elles naissent avec la bonne police et les bonnes mesures.
        apply_theme(load_prefs().get("theme", "system"))
        self.state = AppState()
        self.settings_page = SettingsPage()
        self.source_page = SourcePage(self.state)
        self.projection_page = ProjectionPage(self.state, self.settings_page.settings, self.settings_page.engine)
        self.convert_page = ConvertPage(self.state, self.settings_page.settings, self.settings_page.engine)
        self.journal_page = JournalPage()

        self.steps = QListWidget()
        self.steps.setObjectName("sidebar")
        self.steps.setIconSize(QSize(22, 22))
        self.steps.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.steps.setSpacing(3)

        # Panneau latéral unifié PolyVault 3D (emblème hexagonal + étapes)
        self.sidebar_panel = QFrame()
        self.sidebar_panel.setObjectName("sidebarPanel")
        self.sidebar_panel.setFixedWidth(232)
        self._brand_icon = QLabel()
        self._brand_icon.setPixmap(brand_pixmap(26))
        self._brand_title = QLabel("DracoConv")
        self._brand_title.setObjectName("brandTitle")
        self._brand_sub = QLabel("PolyVault Studio")
        self._brand_sub.setObjectName("brandSub")
        brand_text = QVBoxLayout()
        brand_text.setSpacing(0)
        brand_text.addWidget(self._brand_title)
        brand_text.addWidget(self._brand_sub)
        brand_row = QHBoxLayout()
        brand_row.setContentsMargins(10, 10, 10, 8)
        brand_row.setSpacing(9)
        brand_row.addWidget(self._brand_icon)
        brand_row.addLayout(brand_text, 1)
        brand_div = QFrame()
        brand_div.setFrameShape(QFrame.Shape.HLine)
        sidebar_layout = QVBoxLayout(self.sidebar_panel)
        sidebar_layout.setContentsMargins(6, 4, 6, 8)
        sidebar_layout.setSpacing(6)
        sidebar_layout.addLayout(brand_row)
        sidebar_layout.addWidget(brand_div)
        sidebar_layout.addWidget(self.steps, 1)

        # Compagnon PolyVault 3D Studio (statut live + ouverture en 1 clic)
        self.polyvault_card = QFrame()
        self.polyvault_card.setObjectName("polyvaultCard")
        self.polyvault_title = QLabel()
        self.polyvault_title.setObjectName("polyvaultTitle")
        self.polyvault_badge = QLabel()
        self.polyvault_badge.setObjectName("polyvaultBadge")
        self.polyvault_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.polyvault_open_button = QPushButton()
        self.polyvault_open_button.setObjectName("polyvaultOpenBtn")
        self.polyvault_open_button.clicked.connect(self._open_polyvault)
        pv_header = QHBoxLayout()
        pv_header.setContentsMargins(0, 0, 0, 0)
        pv_header.setSpacing(6)
        pv_header.addWidget(self.polyvault_title, 1)
        pv_header.addWidget(self.polyvault_badge)
        pv_layout = QVBoxLayout(self.polyvault_card)
        pv_layout.setContentsMargins(10, 9, 10, 9)
        pv_layout.setSpacing(7)
        pv_layout.addLayout(pv_header)
        pv_layout.addWidget(self.polyvault_open_button)
        sidebar_layout.addWidget(self.polyvault_card)

        entry = find_polyvault_entrypoint()
        self._polyvault_status: dict[str, object] = {
            "installed": entry is not None,
            "running": False,
            "entrypoint": str(entry) if entry is not None else None,
        }
        self._polyvault_probe = _PolyVaultProbe(self)
        self._polyvault_probe.probed.connect(self._apply_polyvault_status)
        self._polyvault_probe.start()

        self.pages = QStackedWidget()
        for page in (self.source_page, self.settings_page, self.projection_page, self.convert_page,
                     self.journal_page):
            self.pages.addWidget(page)
            self.steps.addItem("")
        self.previous_button = QPushButton()
        self.next_button = QPushButton()
        self.summary_bar = SummaryBar(self.source_page.direction_combo, self.settings_page.profile_combo)
        navigation = QHBoxLayout()
        navigation.addStretch(1)
        navigation.addWidget(self.previous_button)
        navigation.addWidget(self.next_button)
        right = QVBoxLayout()
        # Sur un petit écran, l'étape défile au lieu d'imposer sa hauteur à la fenêtre.
        self.page_scroll = QScrollArea()
        self.page_scroll.setWidgetResizable(True)
        self.page_scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self.page_scroll.setWidget(self.pages)
        right.addWidget(self.page_scroll, 1)
        right.addLayout(navigation)
        central = QWidget()
        body = QHBoxLayout()
        body.setSpacing(12)
        body.addWidget(self.sidebar_panel)
        body.addLayout(right, 1)
        whole = QVBoxLayout(central)
        whole.setContentsMargins(12, 8, 12, 12)
        whole.setSpacing(12)
        whole.addWidget(self.summary_bar)
        whole.addLayout(body, 1)
        self.setCentralWidget(central)
        self.resize(1280, 860)

        self.language_menu = self.menuBar().addMenu("")
        group = QActionGroup(self)
        self.language_actions: dict[str, QAction] = {}
        for code, name in _LANGUAGE_NAMES.items():
            action = QAction(name, self, checkable=True)
            action.setChecked(code == get_language())
            action.triggered.connect(lambda _checked=False, code=code: self.set_language(code))
            group.addAction(action)
            self.language_menu.addAction(action)
            self.language_actions[code] = action

        self.theme_menu = self.menuBar().addMenu("")
        theme_group = QActionGroup(self)
        self.theme_actions = {}
        for name in THEMES:
            action = QAction("", self, checkable=True)
            action.triggered.connect(lambda _checked=False, name=name: self.set_theme(name))
            theme_group.addAction(action)
            self.theme_menu.addAction(action)
            self.theme_actions[name] = action
        self._theme = "system"
        QApplication.styleHints().colorSchemeChanged.connect(self._system_theme_changed)
        self.set_theme(load_prefs().get("theme", "system"), persist=False)

        self.tools_menu = self.menuBar().addMenu("")
        self.duplicates_action = QAction("", self)
        self.duplicates_action.triggered.connect(self.show_duplicates)
        self.tools_menu.addAction(self.duplicates_action)
        self.watch_action = QAction("", self)
        self.watch_action.triggered.connect(self.show_watch)
        self.tools_menu.addAction(self.watch_action)

        # Trancheur utilisé par le clic droit « Ouvrir dans le trancheur » sur les .drc.
        self.slicer_menu = self.menuBar().addMenu("")
        self.slicer_menu.aboutToShow.connect(self._fill_slicer_menu)

        from .. import updates

        self.help_menu = self.menuBar().addMenu("")
        self.updates_action = QAction("", self, checkable=True)
        self.updates_action.setChecked(updates.enabled())
        self.updates_action.toggled.connect(updates.set_enabled)
        self.project_action = QAction("", self)
        self.project_action.triggered.connect(
            lambda: QDesktopServices.openUrl(QUrl("https://github.com/DrFreeman001/dracoconv")))
        self.help_menu.addAction(self.updates_action)
        self.help_menu.addAction(self.project_action)
        self._new_version = None
        self._update_notice = _UpdateNotice(self)
        self._update_notice.found.connect(self._show_new_version)
        if updates.due():
            self._update_notice.start()

        self.steps.currentRowChanged.connect(self._show_step)
        self.previous_button.clicked.connect(lambda: self._move(-1))
        self.next_button.clicked.connect(lambda: self._move(1))
        self.source_page.scan_started.connect(self._refresh_overview)
        self.settings_page.profiles_changed.connect(self.summary_bar.sync)
        self.projection_page.sampled.connect(lambda _projection: self._refresh_overview())
        self.convert_page.plan_changed.connect(self._refresh_overview)
        self.summary_bar.convert_requested.connect(self._convert_now)
        self.summary_bar.theme_toggle_requested.connect(lambda: self.set_theme("light" if is_dark() else "dark"))
        self.summary_bar.language_toggle_requested.connect(
            lambda: self.set_language("en" if get_language() == "fr" else "fr"))
        self.source_page.scanned.connect(self._inventory_changed)
        self.source_page.invalidated.connect(self._inventory_dropped)
        self.source_page.direction_changed.connect(self._direction_changed)
        self.settings_page.changed.connect(self._settings_changed)
        self.settings_page.command_context = self._command_context
        self.convert_page.options_changed.connect(self.settings_page.refresh_command)
        self.projection_page.quality_ready.connect(
            lambda _q: self.settings_page.set_reference_extent(self.state.reference_extent))
        self.convert_page.journal_changed.connect(self.journal_page.load)
        self._taskbar = TaskbarProgress()
        self.convert_page.running_changed.connect(self._batch_running)
        self.convert_page.progressed.connect(self._batch_progress)
        self.convert_page.finished.connect(self._batch_finished)
        self.journal_page.retry_requested.connect(self._retry)

        self.steps.setCurrentRow(0)
        self.steps.setFocus()
        pad_spin_boxes(self)
        self.retranslate()
        # Glisser-déposer : fichiers et dossiers lâchés n'importe où sur la fenêtre, comme le clic droit.
        self.setAcceptDrops(True)

    @staticmethod
    def _dropped_paths(mime) -> list[Path]:
        if not mime.hasUrls():
            return []
        return [Path(url.toLocalFile()) for url in mime.urls() if url.isLocalFile() and url.toLocalFile()]

    @staticmethod
    def _accept_copy(event) -> None:
        """Toujours une copie : accepter un déplacement autoriserait la source à effacer ses fichiers."""
        event.setDropAction(Qt.DropAction.CopyAction)
        event.accept()

    def dragEnterEvent(self, event) -> None:  # noqa: N802 - API Qt
        if self._dropped_paths(event.mimeData()):
            self._accept_copy(event)
        else:
            event.ignore()

    def dragMoveEvent(self, event) -> None:  # noqa: N802 - API Qt
        self.dragEnterEvent(event)

    def dropEvent(self, event) -> None:  # noqa: N802 - API Qt
        paths = self._dropped_paths(event.mimeData())
        if not paths:
            event.ignore()
            return
        self._accept_copy(event)
        self.open_paths(paths, add=bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier))

    def open_paths(self, paths, direction: str | None = None, add: bool | None = None) -> None:
        """Ouvre des fichiers ou dossiers et ramène la fenêtre devant.

        Ils remplacent la sélection actuelle, ou s'y ajoutent si ``add``. Sans consigne (clic droit de
        l'Explorateur), seuls s'ajoutent ceux qui arrivent dans la foulée des précédents. Pendant un lot,
        rien ne change : les chemins attendent sa fin.
        """
        from .launch import infer_direction

        paths = list(paths)
        if not paths:
            return
        direction = direction or infer_direction(paths)
        now = monotonic()
        if add is None:
            last = self._last_opened
            add = last is not None and last[1] == direction and now - last[0] < _SAME_SELECTION_S
            self._last_opened = (now, direction)
        else:
            self._last_opened = None
        if self.convert_page.running():
            self._queued.append((paths, direction, add))
            count = sum(len(queued) for queued, _, _ in self._queued)
            self.statusBar().showMessage(tr("gui.batch.queued", n=count))
            self.bring_to_front()
            return
        self.steps.setCurrentRow(0)
        self.source_page.open_paths(paths, direction, add)
        self.bring_to_front()

    def show_duplicates(self):
        """Fenêtre « Doublons » sur les dossiers de l'étape Source."""
        from .duplicates_dialog import DuplicatesDialog

        dialog = DuplicatesDialog(list(self.state.roots), self.convert_page.workers_spin.value(), self)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.show()
        return dialog

    def show_watch(self):
        """Fenêtre « Dossiers surveillés »."""
        from .watch_dialog import WatchDialog

        dialog = WatchDialog(self)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.show()
        return dialog

    def _fill_slicer_menu(self) -> None:
        """Trancheurs trouvés sur ce PC, choix automatique, ou autre programme : relu à chaque ouverture."""
        from .. import slicer

        menu = self.slicer_menu
        menu.clear()
        group = QActionGroup(menu)
        pref = load_prefs().get("slicer") or ""
        found = slicer.find_slicers()
        current = slicer.chosen()

        def add(text: str, value, checked: bool) -> None:
            action = QAction(text, menu, checkable=True)
            action.setChecked(checked)
            action.triggered.connect(lambda _checked=False, value=value: slicer.choose(value))
            group.addAction(action)
            menu.addAction(action)

        auto_name = current[0] if current and not pref else (
            next((slicer.label(exe) for exe in found.values()), None))
        add(tr("gui.slicer.auto", name=auto_name) if auto_name else tr("gui.slicer.auto_none"), None, not pref)
        paths = {str(exe).lower() for exe in found.values()}
        for exe in found.values():
            add(slicer.label(exe), exe, pref.lower() == str(exe).lower())
        if pref and pref.lower() not in paths:
            add(Path(pref).stem, pref, True)
        menu.addSeparator()
        other = QAction(tr("gui.slicer.other"), menu)
        other.triggered.connect(self._pick_slicer)
        menu.addAction(other)
        hint = QAction(tr("gui.slicer.hint"), menu)
        hint.setEnabled(False)
        menu.addAction(hint)

    def _pick_slicer(self) -> None:
        from PySide6.QtWidgets import QFileDialog

        from .. import slicer

        path, _ = QFileDialog.getOpenFileName(self, tr("gui.slicer.pick"), "", tr("gui.slicer.programs") + " (*.exe)")
        if path:
            slicer.choose(path)

    def _batch_running(self, running: bool) -> None:
        self.source_page.setEnabled(not running)
        self.journal_page.set_running(running)
        if not running and self._queued:
            QTimer.singleShot(0, self._open_queued)

    def _open_queued(self) -> None:
        """Ouvre ce qui est arrivé pendant le lot, dans l'ordre."""
        if self.convert_page.running():  # relancé entre-temps : attendre encore
            return
        queued, self._queued = self._queued, []
        self.statusBar().clearMessage()
        if queued:
            self.steps.setCurrentRow(0)
        for paths, direction, add in queued:
            self.source_page.open_paths(paths, direction, add)

    def _batch_progress(self, done: int, total: int) -> None:
        hwnd = int(self.winId())
        if done < 0:
            self._show_batch_result(ERROR)
        else:
            self._taskbar.set_value(hwnd, done, total, ERROR if self.convert_page.failures else NORMAL)

    def _clear_taskbar(self) -> None:
        self._taskbar.set_state(int(self.winId()), NO_PROGRESS)

    def changeEvent(self, event) -> None:  # noqa: N802 - API Qt
        # Rouge ou jaune reste affiché jusqu'à ce que l'utilisateur revienne voir la fenêtre.
        if event.type() == QEvent.Type.ActivationChange and self.isActiveWindow() and self._batch_result_shown:
            self._batch_result_shown = False
            self._clear_taskbar()
        super().changeEvent(event)

    def _show_batch_result(self, state: int) -> None:
        self._taskbar.set_state(int(self.winId()), state)
        self._batch_result_shown = state != NO_PROGRESS
        if self._batch_result_shown and self.isActiveWindow():
            QTimer.singleShot(8_000, self, self._forget_batch_result)

    def _forget_batch_result(self) -> None:
        if self._batch_result_shown and not self.convert_page.running():
            self._batch_result_shown = False
            self._clear_taskbar()

    def _retry(self, path: Path) -> None:
        """Relance les échecs du journal affiché, dans le mode de ce lot."""
        if self.convert_page.running():
            return
        if path != self.convert_page.last_journal:  # lot d'une autre session : sa confirmation est loin
            options = self.journal_page.batch_options()
            if options is not None and options.originals == "replace" and QMessageBox.question(
                    self, tr("gui.journal.retry"), tr("gui.convert.replace_confirm")) != QMessageBox.StandardButton.Yes:
                return
        self.convert_page.retry_failed(path)

    def _batch_finished(self, summary: dict) -> None:
        self._last_batch = {"pending": 0, "failed": 0, **summary}
        self._refresh_overview()
        self._show_batch_result(PAUSED if summary.get("paused") else ERROR if summary.get("failed") else NO_PROGRESS)
        if not self.isActiveWindow():
            self._notify(summary)

    def _notify(self, summary: dict) -> None:
        """Notification Windows de fin de lot, quand la fenêtre n'est pas au premier plan."""
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        icon = QFileIconProvider().icon(QFileInfo(sys.executable))
        if icon.isNull():
            icon = self.style().standardIcon(QStyle.StandardPixmap.SP_DialogApplyButton)
        title = tr("gui.notify.paused" if summary.get("paused") else "gui.notify.finished")
        body = tr("gui.notify.body", done=summary.get("done", 0), failed=summary.get("failed", 0),
                  skipped=summary.get("skipped", 0))
        saved = summary.get("bytes_before", 0) - summary.get("bytes_after", 0)
        if saved > 0:
            body += " " + tr("gui.notify.saved", size=format_size(saved))
        tray = QSystemTrayIcon(icon, self)
        tray.setToolTip("dracoconv")
        tray.messageClicked.connect(self.bring_to_front)
        tray.activated.connect(lambda _reason: self.bring_to_front())
        tray.show()
        tray.showMessage(title, body, QSystemTrayIcon.MessageIcon.Information, 10_000)
        self._last_notification = (title, body)
        # L'icône ne sert qu'à porter la notification : elle disparaît ensuite.
        QTimer.singleShot(20_000, tray.deleteLater)

    def bring_to_front(self) -> None:
        if self.isMinimized():
            self.showNormal()
        self.raise_()
        self.activateWindow()

    def _show_step(self, row: int) -> None:
        for index in range(self.pages.count()):  # seule l'étape affichée compte dans la hauteur à faire défiler
            policy = QSizePolicy.Policy.Preferred if index == row else QSizePolicy.Policy.Ignored
            self.pages.widget(index).setSizePolicy(policy, policy)
        self.pages.setCurrentIndex(row)
        self.page_scroll.verticalScrollBar().setValue(0)
        self._update_navigation()
        page = self.pages.widget(row)
        if page is self.projection_page:
            self.projection_page.refresh_instant()
        elif page is self.convert_page:
            self.convert_page.refresh_plan()
        elif page is self.journal_page:
            self.journal_page.refresh_list()

    # -- navigation et vue d'ensemble ------------------------------------------------------------

    def _reachable(self, row: int) -> bool:
        """Gain et conversion n'ont de sens qu'avec des fichiers ; les autres étapes s'ouvrent toujours."""
        return _STEPS[row] not in ("projection", "convert") or bool(self.state.roots)

    def _neighbour(self, offset: int) -> int | None:
        row = self.steps.currentRow() + offset
        while 0 <= row < len(_STEPS):
            if self._reachable(row):
                return row
            row += offset
        return None

    def _move(self, offset: int) -> None:
        row = self._neighbour(offset)
        if row is not None:
            self.steps.setCurrentRow(row)

    def _update_navigation(self) -> None:
        self.previous_button.setEnabled(self._neighbour(-1) is not None)
        self.next_button.setEnabled(self._neighbour(1) is not None)

    def step_status(self, step: str) -> str:
        """État d'une étape : done, action (à faire), running, error, idle (rien à signaler) ou locked."""
        inventory, convert = self.state.inventory, self.convert_page
        if not self._reachable(_STEPS.index(step)):
            return "locked"
        if step == "source":
            if inventory is None:
                return "running" if self.source_page.busy() else "action"
            return "done" if inventory.count() else "action"
        if step == "settings":
            return "done"
        if step == "projection":
            if inventory is None or self.state.direction == "decode":
                return "idle"
            return "done" if self.state.projection is not None else "idle"
        if step == "convert":
            if convert.running():
                return "running"
            if convert.plan_ready():
                return "action"
            return "done" if self._last_batch is not None and not self._last_batch["pending"] else "idle"
        if self._last_batch is None:
            return "idle"
        return "error" if self._last_batch["failed"] else "done"

    def _refresh_overview(self) -> None:
        """Bandeau, pastilles des étapes et boutons Précédent / Suivant."""
        for row, step in enumerate(_STEPS):
            status, item = self.step_status(step), self.steps.item(row)
            item.setIcon(badge(status, _BADGE_SIGNS.get(status) or str(row + 1)))
            item.setToolTip(tr("gui.status." + status))
            item.setData(Qt.ItemDataRole.AccessibleDescriptionRole, tr("gui.status." + status))
            flags = item.flags()
            enabled = flags | Qt.ItemFlag.ItemIsEnabled if status != "locked" else flags & ~Qt.ItemFlag.ItemIsEnabled
            if enabled != flags:
                item.setFlags(enabled)
        self._update_navigation()
        encoding = self.state.direction == "encode"
        self.summary_bar.show_figures(self.state.inventory, self.state.projection if encoding else None,
                                      self.source_page.busy())
        self.summary_bar.profile_combo.setEnabled(encoding)
        self.summary_bar.direction_combo.setEnabled(not self.convert_page.running())
        self.summary_bar.convert_button.setEnabled(self.convert_page.plan_ready())

    def _convert_now(self) -> None:
        self.steps.setCurrentRow(_STEPS.index("convert"))
        self.convert_page.start_confirmed()

    def _inventory_changed(self, _inventory) -> None:
        self.projection_page.settings_changed()
        self.convert_page.refresh_plan()

    def _inventory_dropped(self) -> None:
        """Dossiers ou filtres changés : le plan et la projection se vident sans attendre la nouvelle analyse."""
        self.projection_page.settings_changed()
        self.convert_page.refresh_plan()
        self.settings_page.refresh_command()

    def _command_context(self) -> CommandContext:
        return CommandContext(self.state.direction, list(self.state.roots),
                              self.source_page.command_options() + self.convert_page.command_options())

    def _settings_changed(self) -> None:
        self.projection_page.settings_changed()
        self.convert_page.refresh_plan()

    def _direction_changed(self, direction: str) -> None:
        self.state.inventory = None
        self.state.projection = None
        self.settings_page.decode_note.setVisible(direction == "decode")
        self.projection_page.refresh_instant()
        self.convert_page.direction_changed()

    def set_theme(self, name: str, persist: bool = True) -> None:
        name = name if name in THEMES else "system"
        self._theme = name
        QApplication.instance().setProperty("dracoconvTheme", name)
        apply_theme(name)
        self.theme_actions[name].setChecked(True)
        if persist:
            save_prefs({"theme": name})
        self._refresh_theme_details()

    def _system_theme_changed(self, scheme) -> None:
        if QApplication.instance().property("dracoconvTheme") == "system":
            apply_theme("system", system_scheme=scheme)
            self._refresh_theme_details()

    def _refresh_theme_details(self) -> None:
        warning = status_color("action").name()
        self.convert_page.warning_label.setStyleSheet(f"color: {warning}; font-weight: 600;")
        self._brand_icon.setPixmap(brand_pixmap(26))
        self._refresh_overview()
        self.projection_page._draw_chart()

    def set_language(self, lang: str) -> None:
        set_language(lang)
        save_prefs({"language": lang})
        self.language_actions[lang].setChecked(True)
        self.retranslate()

    def _show_new_version(self, version: str) -> None:
        from .. import updates

        self._new_version = version
        label = QLabel()
        label.setOpenExternalLinks(True)
        label.setText(f'<a href="{updates.RELEASES}">' + tr("gui.update.available", version=version) + "</a>")
        self.statusBar().addPermanentWidget(label)

    def _apply_polyvault_status(self, status: dict) -> None:
        self._polyvault_status = dict(status)
        state = "running" if status.get("running") else ("installed" if status.get("installed") else "missing")
        self.polyvault_badge.setProperty("state", state)
        self.polyvault_badge.setText(tr(f"gui.polyvault.status.{state}"))
        style = self.polyvault_badge.style()
        style.unpolish(self.polyvault_badge)
        style.polish(self.polyvault_badge)

    def _open_polyvault(self) -> dict[str, object]:
        result = open_in_polyvault(list(self.state.roots))
        if not result.get("ok"):
            self.statusBar().showMessage(tr("gui.polyvault.not_found"), 5000)
        return result

    def retranslate(self) -> None:
        self.setWindowTitle(tr("gui.title"))
        self.help_menu.setTitle(tr("gui.menu.help"))
        self.slicer_menu.setTitle(tr("gui.menu.slicer"))
        self.tools_menu.setTitle(tr("gui.menu.tools"))
        self.duplicates_action.setText(tr("gui.dupes.action"))
        self.watch_action.setText(tr("gui.watch.action"))
        self.updates_action.setText(tr("gui.update.check"))
        self.project_action.setText(tr("gui.update.project"))
        self.theme_menu.setTitle(tr("gui.menu.theme"))
        for name, action in self.theme_actions.items():
            action.setText(tr("gui.theme." + name))
        self.language_menu.setTitle(tr("gui.menu.language"))
        for row, step in enumerate(_STEPS):
            self.steps.item(row).setText(tr(f"gui.step.{step}"))
        self.polyvault_title.setText(tr("gui.polyvault.title"))
        self.polyvault_open_button.setText(tr("gui.polyvault.open"))
        self._apply_polyvault_status(self._polyvault_status)
        self.previous_button.setText(tr("gui.nav.previous"))
        self.next_button.setText(tr("gui.nav.next"))
        for page in (self.source_page, self.settings_page, self.projection_page, self.convert_page,
                     self.journal_page):
            page.retranslate()
        self.summary_bar.retranslate()
        self.summary_bar.sync()
        self._refresh_overview()

    def closeEvent(self, event) -> None:  # noqa: N802 - API Qt
        self.source_page.wait()
        self.projection_page.stop()
        self.convert_page.wait()
        super().closeEvent(event)
