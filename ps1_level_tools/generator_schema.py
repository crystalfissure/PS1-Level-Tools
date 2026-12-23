"""Generator Alignment & Level Specification Contract (`ps1_level_tools/generator_schema.py`).

Bridges external level-generation and corpus-analysis pipelines (Spyro 1/2/3 trilogy &
Muppet Monster Adventure level analyzers) with `ps1_level_tools` (`planner.py`, `contract.py`,
`ground.py`, and single-material texture atlas workflows for sprotile).
"""

from __future__ import annotations
from dataclasses import dataclass, field, asdict
from typing import Dict, List, Optional, Tuple
import json
import math


def _vector(value, size, label):
    if len(value) != size or not all(math.isfinite(float(v)) for v in value):
        raise ValueError(f'{label} must contain {size} finite coordinates')


def _positive(value, label):
    if not math.isfinite(value) or value <= 0:
        raise ValueError(f'{label} must be finite and positive')

# Canonical game proportion profiles (extending planner.GAMES with Muppet Monster Adventure 'MMA')
GAME_PROFILES: Dict[str, Tuple[float, float, float, float]] = {
    "S1": (1.00, 1.00, 0.50, 0.50),   # Spyro the Dragon (1998)
    "S2": (0.90, 0.75, 0.25, 0.50),   # Spyro 2: Ripto's Rage! / Gateway to Glimmer (1999)
    "S3": (0.86, 0.50, 0.25, 0.25),   # Spyro: Year of the Dragon (2000)
    "MMA": (0.92, 0.80, 0.30, 0.45),  # Muppet Monster Adventure (2000)
}

VALID_AREA_KINDS = (
    "ARRIVAL", "CONNECTOR", "PLATEAU", "BREATHER", "CHALLENGE", "FINALE", "CUSTOM"
)

VALID_JOINS = (
    "AUTO", "THROAT", "ARCH", "BRIDGE", "TUNNEL", "RAMP", "LEDGE"
)

VALID_SURFACE_ROLES = (
    "grass", "rock", "paving", "floor", "mouth", "exterior", "water", "shore", "unassigned"
)


@dataclass(frozen=True)
class AtlasTileRect:
    """Single tile region inside a shared level texture atlas (for sprotile / single-material workflows)."""
    tile_id: str
    u_min: float
    v_min: float
    u_max: float
    v_max: float
    rotation_deg: int = 0   # 0, 90, 180, 270
    flip_x: bool = False
    flip_y: bool = False
    surface_role: str = "unassigned"

    def validate(self) -> None:
        if not (0.0 <= self.u_min < self.u_max <= 1.0 and 0.0 <= self.v_min < self.v_max <= 1.0):
            raise ValueError(f"Tile '{self.tile_id}' has out-of-bounds UV rect: "
                             f"({self.u_min}, {self.v_min}) -> ({self.u_max}, {self.v_max})")
        if self.rotation_deg not in (0, 90, 180, 270):
            raise ValueError(f"Tile '{self.tile_id}' rotation must be 0, 90, 180, or 270 (got {self.rotation_deg})")
        if self.surface_role not in VALID_SURFACE_ROLES:
            raise ValueError(f"Unknown surface role '{self.surface_role}' on tile '{self.tile_id}'")

    def uv_corners(self) -> List[Tuple[float, float]]:
        """Return 4 quad UV corners [(u0,v0), (u1,v1), (u2,v2), (u3,v3)] with rotation/flip applied."""
        self.validate()
        u0, u1 = (self.u_max, self.u_min) if self.flip_x else (self.u_min, self.u_max)
        v0, v1 = (self.v_max, self.v_min) if self.flip_y else (self.v_min, self.v_max)
        corners = [(u0, v0), (u1, v0), (u1, v1), (u0, v1)]
        steps = (self.rotation_deg // 90) % 4
        return corners[steps:] + corners[:steps]


@dataclass
class PortSpec:
    """Connection boundary port on an area or piece (maps to `contract.set_ports`)."""
    port_id: str
    origin: Tuple[float, float, float]
    normal: Tuple[float, float, float]
    width: float = 4.096
    height: float = 4.096
    join_kind: str = "AUTO"

    def validate(self):
        if not self.port_id or self.join_kind not in VALID_JOINS:
            raise ValueError('Port requires an ID and a supported join kind')
        _vector(self.origin, 3, 'Port origin')
        _vector(self.normal, 3, 'Port normal')
        if sum(v*v for v in self.normal) < 1e-12:
            raise ValueError('Port normal cannot be zero')
        _positive(self.width, 'Port width')
        _positive(self.height, 'Port height')


@dataclass
class AreaNodeSpec:
    """Single level zone/room footprint compatible with `planner.py` and `ground.py`."""
    uid: str
    name: str
    kind: str = "PLATEAU"
    style: str = "BUILT"
    join: str = "AUTO"
    elevation: float = 0.0
    room_height: float = 6.144
    enclosure: float = 0.0
    colour: Tuple[float, float, float] = (0.8, 0.6, 0.3)
    boundary_xy: List[Tuple[float, float]] = field(default_factory=list)
    holes_xy: List[List[Tuple[float, float]]] = field(default_factory=list)
    ports: List[PortSpec] = field(default_factory=list)
    role_tile_map: Dict[str, str] = field(default_factory=dict)  # surface_role -> tile_id

    def validate(self) -> None:
        if not self.uid:
            raise ValueError('Area UID cannot be empty')
        if self.style not in {'NATURAL', 'BUILT'}:
            raise ValueError('Area style must be NATURAL or BUILT')
        if self.kind not in VALID_AREA_KINDS:
            raise ValueError(f"Area '{self.name}' has invalid kind '{self.kind}'")
        if self.join not in VALID_JOINS:
            raise ValueError(f"Area '{self.name}' has invalid join '{self.join}'")
        if len(self.boundary_xy) < 3:
            raise ValueError(f"Area '{self.name}' requires at least 3 boundary points (got {len(self.boundary_xy)})")
        for point in self.boundary_xy:
            _vector(point, 2, 'Boundary')
        for hole in self.holes_xy:
            if len(hole) < 3:
                raise ValueError('A hole requires at least three boundary points')
            for point in hole:
                _vector(point, 2, 'Hole')
        _vector(self.colour, 3, 'Area colour')
        _positive(self.room_height, 'Room height')
        if not math.isfinite(self.elevation) or not math.isfinite(self.enclosure) or not 0 <= self.enclosure <= 1:
            raise ValueError('Area elevation must be finite and enclosure between 0 and 1')
        port_ids = set()
        for port in self.ports:
            port.validate()
            if port.port_id in port_ids:
                raise ValueError('Duplicate area port ID')
            port_ids.add(port.port_id)


@dataclass
class RouteLinkSpec:
    """Directed traversal or geometric connection between two AreaNodeSpecs."""
    source_uid: str
    target_uid: str
    source_port_id: Optional[str] = None
    target_port_id: Optional[str] = None
    join_override: str = "AUTO"
    spine_points: List[Tuple[float, float, float]] = field(default_factory=list)
    width: float = 4.096


@dataclass
class LevelGeneratorSpec:
    """Top-level interchange payload between the external level generator and `ps1_level_tools`."""
    schema_version: str = "1.0.0"
    level_name: str = "Untitled_Level"
    game_profile: str = "S1"
    tile_unit: float = 2.048
    atlas_material_name: str = "Level_Atlas"
    colour_attr: str = "Tint"
    encoding: str = "PS1"
    water_level: Optional[float] = None
    atlas_tiles: Dict[str, AtlasTileRect] = field(default_factory=dict)
    areas: List[AreaNodeSpec] = field(default_factory=list)
    routes: List[RouteLinkSpec] = field(default_factory=list)

    def validate(self) -> None:
        if self.schema_version != '1.0.0' or self.encoding not in {'PS1', 'DIRECT'}:
            raise ValueError('Unsupported schema version or colour encoding')
        _positive(self.tile_unit, 'Tile unit')
        if self.water_level is not None and not math.isfinite(self.water_level):
            raise ValueError('Water level must be finite')
        if self.game_profile not in GAME_PROFILES:
            raise ValueError(f"Unsupported game_profile '{self.game_profile}'. Choose from {tuple(GAME_PROFILES)}")
        for tile in self.atlas_tiles.values():
            tile.validate()
        uids = set()
        for area in self.areas:
            area.validate()
            if area.uid in uids:
                raise ValueError(f"Duplicate area UID '{area.uid}'")
            uids.add(area.uid)
            if any(role not in VALID_SURFACE_ROLES or tile not in self.atlas_tiles for role, tile in area.role_tile_map.items()):
                raise ValueError('Area role map references an unknown surface role or atlas tile')
        by_uid = {a.uid: a for a in self.areas}
        for route in self.routes:
            if route.source_uid not in uids or route.target_uid not in uids:
                raise ValueError(
                    f"Route link '{route.source_uid}' -> '{route.target_uid}' references unknown area UID"
                )
            _positive(route.width, 'Route width')
            if route.join_override not in VALID_JOINS:
                raise ValueError('Unsupported route join')
            for point in route.spine_points:
                _vector(point, 3, 'Route spine')
            for uid, port_id in ((route.source_uid, route.source_port_id), (route.target_uid, route.target_port_id)):
                if port_id is not None and port_id not in {p.port_id for p in by_uid[uid].ports}:
                    raise ValueError('Route references an unknown area port')

    def to_json(self, indent: int = 2) -> str:
        self.validate()
        return json.dumps(asdict(self), indent=indent)

    @classmethod
    def from_json(cls, payload: str | dict) -> "LevelGeneratorSpec":
        data = json.loads(payload) if isinstance(payload, str) else payload
        tiles = {
            k: AtlasTileRect(**v) for k, v in data.get("atlas_tiles", {}).items()
        }
        areas = []
        for a in data.get("areas", []):
            ports = [PortSpec(**p) for p in a.get("ports", [])]
            area_copy = dict(a)
            if area_copy.get('style') == 'TEMPLE':
                area_copy['style'] = 'BUILT'
            area_copy["ports"] = ports
            area_copy["colour"] = tuple(area_copy.get("colour", (0.8, 0.6, 0.3)))
            area_copy["boundary_xy"] = [tuple(pt) for pt in area_copy.get("boundary_xy", [])]
            area_copy["holes_xy"] = [[tuple(pt) for pt in h] for h in area_copy.get("holes_xy", [])]
            areas.append(AreaNodeSpec(**area_copy))
        routes = []
        for r in data.get("routes", []):
            r_copy = dict(r)
            r_copy["spine_points"] = [tuple(pt) for pt in r_copy.get("spine_points", [])]
            routes.append(RouteLinkSpec(**r_copy))
        spec = cls(
            schema_version=data.get("schema_version", "1.0.0"),
            level_name=data.get("level_name", "Untitled_Level"),
            game_profile=data.get("game_profile", "S1"),
            tile_unit=float(data.get("tile_unit", 2.048)),
            atlas_material_name=data.get("atlas_material_name", "Level_Atlas"),
            colour_attr=data.get("colour_attr", "Tint"),
            encoding='DIRECT' if data.get('encoding') == 'LINEAR' else data.get("encoding", "PS1"),
            water_level=data.get("water_level"),
            atlas_tiles=tiles,
            areas=areas,
            routes=routes,
        )
        spec.validate()
        return spec
