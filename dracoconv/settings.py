"""Réglages d'une conversion et profils."""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, fields, replace

from .config import config_dir, load_prefs, save_prefs
from .i18n import tr
from .params import CATALOG
from .quality import bits_for_tolerance


@dataclass(frozen=True)
class EncodeSettings:
    compression_level: int = 10
    position_bits: int = 0
    tolerance_mm: float | None = None
    texcoord_bits: int = 10
    normal_bits: int = 8
    generic_bits: int = 8
    skip_attributes: frozenset[str] = frozenset({"normal"})
    point_cloud: bool = False
    preserve_order: bool = False
    keep_topology: bool = True
    metadata: bool = False
    preserve_polygons: bool = False

    def validate(self) -> None:
        for spec in CATALOG.values():
            value = getattr(self, spec.id)
            if spec.type in ("int", "float"):
                if value is None:
                    if spec.default is not None:
                        raise ValueError(f"{spec.id} : valeur requise")
                    continue
                if isinstance(value, bool) or not isinstance(value, (int, float)):
                    raise ValueError(f"{spec.id} : nombre attendu")
                if spec.type == "int" and int(value) != value:
                    raise ValueError(f"{spec.id} : entier attendu")
                if not spec.minimum <= value <= spec.maximum:
                    raise ValueError(f"{spec.id} : {value} hors de [{spec.minimum}, {spec.maximum}]")
            elif spec.type == "bool":
                if not isinstance(value, bool):
                    raise ValueError(f"{spec.id} : oui ou non attendu")
            elif spec.type == "set":
                unknown = set(value) - set(spec.choices)
                if unknown:
                    raise ValueError(f"{spec.id} : valeurs inconnues {sorted(unknown)}")

    def to_json(self) -> str:
        data = asdict(self)
        data["skip_attributes"] = sorted(self.skip_attributes)
        return json.dumps(data, sort_keys=True)

    @classmethod
    def from_json(cls, text: str) -> "EncodeSettings":
        data = json.loads(text)
        known = {f.name for f in fields(cls)}
        data = {k: v for k, v in data.items() if k in known}
        if "skip_attributes" in data:
            data["skip_attributes"] = frozenset(data["skip_attributes"])
        settings = cls(**data)
        settings.validate()
        return settings

    def non_default(self) -> set[str]:
        """Identifiants des paramètres dont la valeur diffère du défaut."""
        return {spec.id for spec in CATALOG.values() if getattr(self, spec.id) != spec.default}


PROFILES: dict[str, EncodeSettings] = {
    "lossless": EncodeSettings(),
    "tolerance": EncodeSettings(tolerance_mm=0.001),
    "fixed_bits": EncodeSettings(position_bits=16),
    "orca": EncodeSettings(),
}


def resolve_bits(settings: EncodeSettings, max_extent: float) -> int:
    """Nombre de bits de position réellement appliqué à un modèle de cette taille."""
    if settings.tolerance_mm is not None:
        return bits_for_tolerance(max_extent, settings.tolerance_mm)
    return settings.position_bits


def resolved(settings: EncodeSettings, max_extent: float) -> EncodeSettings:
    """Réglages où la tolérance est remplacée par le nombre de bits qu'elle implique."""
    if settings.tolerance_mm is None:
        return settings
    return replace(settings, position_bits=resolve_bits(settings, max_extent), tolerance_mm=None)


def _profiles_file():
    return config_dir() / "profiles.json"


def user_profiles() -> dict[str, EncodeSettings]:
    path = _profiles_file()
    if not path.exists():
        return {}
    raw = json.loads(path.read_text(encoding="utf-8"))
    return {name: EncodeSettings.from_json(json.dumps(data)) for name, data in raw.items()}


def _write_profiles(profiles: dict[str, EncodeSettings]) -> None:
    raw = {name: json.loads(s.to_json()) for name, s in profiles.items()}
    _profiles_file().write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8")


def _checked_name(name: str) -> str:
    name = name.strip()
    if not name or name in PROFILES or name == "custom":  # « custom » : réglages sans profil, dans la fenêtre
        raise ValueError(tr("profile.error.reserved", name=name))
    return name


def save_profile(name: str, settings: EncodeSettings) -> None:
    name = _checked_name(name)
    settings.validate()
    profiles = user_profiles()
    profiles[name] = settings
    _write_profiles(profiles)


def rename_profile(old: str, new: str) -> None:
    """Renomme un profil sans changer sa place ; les dossiers surveillés qui l'utilisent suivent."""
    new, profiles = _checked_name(new), user_profiles()
    if old not in profiles:
        raise ValueError(tr("profile.error.unknown", name=old))
    if new == old:
        return
    if new in profiles:
        raise ValueError(tr("profile.error.exists", name=new))
    _write_profiles({new if name == old else name: settings for name, settings in profiles.items()})
    if used_by_watch(old):
        save_prefs({"watch": {**load_prefs()["watch"], "profile": new}})


def used_by_watch(name: str) -> bool:
    """Vrai si les dossiers surveillés convertissent avec ce profil."""
    return (load_prefs().get("watch") or {}).get("profile") == name


def delete_profile(name: str) -> None:
    profiles = user_profiles()
    profiles.pop(name, None)
    _write_profiles(profiles)
