# Copyright 2026 David Wies
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

import math
from dataclasses import dataclass, field

from geometry.models.common import GeoObject, ObjectType


@dataclass
class Point(GeoObject):
    """A UTM point with easting, northing, and altitude coordinates.

    Coordinates are in meters. Easting comes first in tuples (UTM convention).
    ``altitude`` carries a Python default of 0.0, matching the spec rule that
    altitude defaults to 0.0 when absent or null in the JSON file; the UI form
    pre-fills 0.0. The serializer is expected to write ``altitude`` explicitly
    (the ``persistence/`` layer is still a stub, so this is a forward-looking
    contract, not yet enforced).

    A point created by an intersection remembers the two objects it came from in
    ``parent_ids``: it is deleted with either of them and follows them when they
    change.

    Fields
    ------
    easting : float
        UTM easting in metres. Must be finite.
    northing : float
        UTM northing in metres. Must be finite.
    color : str
        Hex colour string for the marker (e.g. ``"#FF0000"``).
    altitude : float
        Elevation above datum in metres; must be finite. Defaults to 0.0 for
        2-D-only use. Declared after ``color`` so it can carry the spec's 0.0
        default — a dataclass forbids a defaulted field before the
        non-default ``color``.
    parent_ids : tuple[str, str] or None
        IDs of the two objects this point is the intersection of: two different
        Line (``ln_``) or Polygon (``pg_``) IDs. Their order carries no meaning.
        ``None`` (the default) means an ordinary point. The constructor converts
        any other iterable to a tuple; it raises ``ValueError`` for a wrong count,
        a repeated ID or a wrong prefix, and ``TypeError`` for a non-iterable.

    See Also
    --------
    geometry.models.common.GeoObject : Shared envelope fields (``id``, ``name``,
        ``type``, ``alpha``, ``visibility``) inherited by every concrete model.
    """

    easting: float
    northing: float
    color: str
    altitude: float = 0.0
    parent_ids: tuple[str, str] | None = None
    type: ObjectType = field(init=False, default="point")

    def __post_init__(self) -> None:
        super().__post_init__()
        if not math.isfinite(self.easting):
            raise ValueError(f"Point.easting must be finite; got {self.easting!r}")
        if not math.isfinite(self.northing):
            raise ValueError(f"Point.northing must be finite; got {self.northing!r}")
        if not math.isfinite(self.altitude):
            raise ValueError(f"Point.altitude must be finite; got {self.altitude!r}")
        if self.parent_ids is not None:
            parent_ids = tuple(self.parent_ids)
            if (
                len(parent_ids) != 2
                or parent_ids[0] == parent_ids[1]
                or not all(
                    isinstance(parent_id, str) and parent_id.startswith(("ln_", "pg_"))
                    for parent_id in parent_ids
                )
            ):
                raise ValueError(
                    f"Point.parent_ids must be None or two different Line ('ln_') or "
                    f"Polygon ('pg_') IDs; got {self.parent_ids!r}"
                )
            self.parent_ids = parent_ids
