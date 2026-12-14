"""Immutable master-source registry for refillable sourced-video families.

Approved posting cuts are not source DNA. A master can enter this registry only
when its original bytes, storage identity, duration, and acquisition authority
are all explicit. Cut windows and derived asset lineage are separate records.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
from typing import Any
from urllib.parse import urlparse


SCHEMA = "content-lab.source-dna-library.v2"
MANIFEST_DIR = Path(__file__).resolve().parents[1] / "recipes/source-dna"
TOKEN = re.compile(r"^[a-z0-9][a-z0-9-]{0,99}$")
SHA256 = re.compile(r"^[0-9a-f]{64}$")
FILENAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._ -]{0,199}$")
TOP_FIELDS = {"schema", "libraryId", "format", "pageId", "masters"}
MASTER_FIELDS = {
    "sourceId", "sha256", "bytes", "filename", "mimeType", "storageKey",
    "durationMs", "sourceOffsetMs", "provenance",
}
PROVENANCE_FIELDS = {"sourceUrl", "acquiredAt", "authority"}
ORIGIN_FIELDS = {"originSourceId", "originStartMs", "originEndMs"}
# A master's place in its page's pool (Eric 2026-10-22). Absent means primary:
# the page's main footage, cut as much as possible. A backup is cut only when
# the primaries have no fresh window, or as an occasional variety cut
# (services/control_plane_sources.py plan_source_cuts). A backup is added only
# by a reviewed commit to this registry; nothing automatic writes it.
MASTER_ROLES = ("primary", "backup")
# A backup master may declare its own brightness (Eric 2026-10-22). Brightness
# only, inside GRADE_OVERRIDE_BOUNDS; applied at cut time on clip-varying pages
# (refused at parse time on any other page) and written into the clip's
# receipt. Lead 2026-10-26: BTL backups render at the page look, so they
# declare none. The master file itself is never re-encoded.
GRADE_OVERRIDE_BOUNDS = {"brightness": (0.4, 1.0)}
MIME_TYPES = {"video/mp4", "video/quicktime"}
MAX_MANIFEST_BYTES = 1_048_576
MAX_MASTERS = 500
MAX_SOURCE_BYTES = 20_000_000_000
MAX_DURATION_MS = 86_400_000

# Retired masters (Rule #1): footage retired network-wide must never come back
# into a source-DNA library as a fresh primary or a backup. A retired SHA may
# remain ONLY as a library's single original primary (the immutable historical
# library of a page that has since moved on, e.g. the retired old-tt library),
# so history stays pinned without making the retired footage cuttable again.
# The canonical list = control-plane tools/originality/origguard/retired-origins.json
# (origin-keyed; originality runs `origguard lab-check --registry <lab>/recipes/source-dna`
# before each Lab gap that touches source-dna, which fails on drift either way).
RETIRED_MASTER_SHAS = frozenset({
    # 3816ff5c = IMG_4962 family (BTL v1 + automation-v1).
    "3816ff5c4c79d73eff1694cc21f3644aff18bb68c3a97ca5b8306316feda1314",
    # c434bf96 = pov-dirt-bike footage shared between chase.miles.4l and
    # soul.revival83 (sibling 9ff3fe74, ~103 s overlap).
    "c434bf9678fbaa20b9b081c68260cca75eb3dd109ddc1cb82df556ec59ae5bd5",
    # 40da2ab7 = izzyfliessolo, channel "Beautiful World 4K Film Music": third-party channel mark kept in frame (claude-verify 12-12 ruling).
    "40da2ab7902577407d471052d7dfb07431a8da5164eed3844dbd9d18974d391a",
    # c63b12c8 = ellie.dayze, channel "Scenic Relaxation": third-party channel mark kept in frame (claude-verify 12-12 ruling).
    "c63b12c8ae5d0285102d896b2935c51537d5789a1eaade00e8c7ced0e453b137",
    # 2cf78822 = kirkenblocks, channel "4K JAPAN": third-party channel mark kept in frame (claude-verify 12-12 ruling).
    "2cf788225e3c308525a1f5ec8249c2e36ec736d5736e593a556e6ef062fef2d3",
    # 7eaf07a4 = pen.pal3, channel "Scenes By Sevy": third-party channel mark kept in frame (claude-verify 12-12 ruling).
    "7eaf07a49bb20277397567f128080f16b58ae37ae6de975ee58feeee898cd3c9",
    # 4d4e59b5 = friend.tech11, channel "Vagabond Mood": third-party channel mark kept in frame (claude-verify 12-12 ruling).
    "4d4e59b5f07fcb696bc66f1e3ba24e60702bb61de2d151cb9a6440598bea2d35",
    # ba2fb2d0 = tinroof.lou, channel "Bushcraft improvisation": third-party channel mark kept in frame (claude-verify 12-12 ruling).
    "ba2fb2d05f1b1d49d0bfccb9a3d9b52911532569a4989c443e1ffdfc3f3cf853",
    # 3b5c85b3 = dashboardconfessions0, channel "AdventureEveryDay": third-party channel mark kept in frame (claude-verify 12-12 ruling).
    "3b5c85b33e5a61f510cff7532681161a1b7b18b31c112d4b0ec96c43749d49d0",
    # 4f6ff7f4 = fog.line72, channel "Nomadic Ambience": third-party channel mark kept in frame (claude-verify 12-12 ruling).
    "4f6ff7f4041852bf0e24d6e1ae251f3bd9e875a830131abfbcc754da28a74d2f",
    # 0140bfd8 = tender.acres, channel "Scenes By Sevy": third-party channel mark kept in frame (claude-verify 12-12 ruling).
    "0140bfd8d7e51e8405a1daeb42ca068e10723b668e6dc7190829bbb04d6b5339",
    # 5f4927b7 = dixie.james67, channel "AdventureEveryDay": third-party channel mark kept in frame (claude-verify 12-12 ruling).
    "5f4927b7734e4e9b8d42e0e9940da84830adb905a0dd4471d43e50ea91440749",
    # df1d6063 = dixie.james67, channel "AdventureEveryDay": third-party channel mark kept in frame (claude-verify 12-12 ruling).
    "df1d60633490c3eb925efdadbbc42be6f9b940b4d399794e57a21a3e56077f5f",
    # a67df0c3 = friend.tech11, channel "Vagabond Mood": third-party channel mark kept in frame (claude-verify 12-12 ruling).
    "a67df0c382097d46a23e6123395ba3f1860d2e72466f656f8b414a8014d9df06",
    # 4fa225e5 = izzyfliessolo, channel "Beautiful World 4K Film Music": third-party channel mark kept in frame (claude-verify 12-12 ruling).
    "4fa225e534454f060a2ed68336bdd8d65a0366b84901d014ddb56de5306a0899",
    # 66ad7fbb = dashboardconfessions0, channel "AdventureEveryDay": third-party channel mark kept in frame (claude-verify 12-12 ruling).
    "66ad7fbb5871f4d80d08686a813a551c0c3a6a18132c32903cab889eb9b07b7c",
    # 6eb9ef4a = lovenightwalks, channel "Walking Viking": third-party channel mark kept whole just outside the Lab crop (claude-verify 12-12 ruling).
    "6eb9ef4ab3c7ef464105a7b71105f1995efe3bb0b37ed07c49db7f7fea8d396c",
    # 4f4c6c58 = her-midnight-run: the source channel burns a location title into the picture at every stop, found at many times
    # ("TAKEBASHI JCT" from ~215 s, "TANIMACHI JCT" ~535-545 s, "TOKYO TOWER" at the end), so the whole master is retired (lead 12-13 ruling).
    "4f4c6c588965b813d622b8c2f9ea0ce6ecef72f79ba73b7d9b85d17afa6b6e41",
    # 4e2a4757 = city.pines (acct:rail:8e3687edf4da706b5d73cdb5): the source channel burns a location title into the picture at every stop, found
    # at many times (19.6-21.7 s, "LAMBETH BRIDGE" 445-450 s, "LAMBETH SOUTH LONDON" 471-476 s), so the whole master is retired (lead 12-13 ruling).
    "4e2a4757bc3999ece85072a1af189308e34c9e6f56679e9618e124a09ee4cb30",
    # Earlier her-midnight-run and city.pines masters cut from the same title-stamping source videos, retired whole for the same reason (lead 12-13 ruling):
    # d198468a = her-midnight-run, YouTube 83aIRXC9x00 60-660 s.
    "d198468ab411b440d8a5592df20425a66f266a2dfb715a46f8d154749549c9da",
    # 26b30609 = her-midnight-run, YouTube 83aIRXC9x00 700-1300 s.
    "26b306099ba92ec54bcd12a2bb1b40422e45906a8df6acdd51507ed67bcdff02",
    # bfdcf820 = city.pines, YouTube IzX4Uwj9RmM 60-660 s.
    "bfdcf82097ec560827c5527256475fdcb283b9b63bb03875ca5d0b6300e2fe2a",
    # 1db4dbc0 = izzyfliessolo, channel "Beautiful World 4K & Film Music": third-party channel mark kept in frame (claude-verify 12-12 ruling).
    "1db4dbc05f840be50ccc155f76a3964717b3d826e2229a66cd296e03099221b9",
    # 26625275 = tender.acres, channel "Scenes By Sevy": third-party channel mark kept in frame (claude-verify 12-12 ruling).
    "26625275dfda3e2e7e708a9dee2a7a72986cfb393a759c20f1449682df11305a",
    # 27bd72d1 = tender.acres, channel "Scenes By Sevy": third-party channel mark kept in frame (claude-verify 12-12 ruling).
    "27bd72d100aa6f45273c220b7278c4837858d964e8e436306ccec485f7afdb17",
    # 29c71d49 = tender.acres, channel "Scenes By Sevy": third-party channel mark kept in frame (claude-verify 12-12 ruling).
    "29c71d4958eb241704808aa8e7d443fe99b3639c58c2bbbf278d5c6201974d7a",
    # 2b92acbe = tender.acres, channel "Scenes By Sevy": third-party channel mark kept in frame (claude-verify 12-12 ruling).
    "2b92acbe379c1217bd11040e5d5c6d29c72f0437b3e4c0d2bae2a1b0deaeef48",
    # 6e38aa63 = tender.acres, channel "Scenes By Sevy": third-party channel mark kept in frame (claude-verify 12-12 ruling).
    "6e38aa63a11a71d70cc15e9ae7606edb27fa6b49a04f640d1262caf218a486e4",
    # Earlier izzyfliessolo masters from the same "Beautiful World 4K & Film Music" channel as 40da2ab7 and 4fa225e5: the channel mark sits at
    # bottom centre for the whole length, a third-party channel mark kept in frame, so each whole master is retired (t-rsi 12-13 frame check, lead 12-13 ruling).
    # 400919d4 = izzyfliessolo, 339 s master: mark at bottom centre from start to end, no clean span.
    "400919d4a86fd2b6631a09268934cd08b739693f298c790a095b72eac407dcba",
    # 8dfafbc2 = izzyfliessolo, 600 s master: mark at bottom centre from start to end.
    "8dfafbc2385ca61b7a9b35958a3179530ab4159fc0eed720ac411e5e3940f651",
    # fa5a8c63 = izzyfliessolo, 73 s master: mark at bottom centre from start to end.
    "fa5a8c630535623d522064721220469f5f7a47038918fbfd2b9d28d431cf94d7",
    # b471c36e = izzyfliessolo, 600 s master: mark at bottom centre from start to end, plus a full-frame
    # "Welcome to ... Beautiful World 4k film" card at 574.5-578.5 s.
    "b471c36ef6258e71f7ab7b961dbfd1505f3f55b3b531dfb4646c92f2e155fe20",
    # Every other master cut from the "Scenes By Sevy" video 7eaf07a4 came from (YouTube fKwwyst4e6M, found by each master's own source
    # record): another channel's footage, coordinator's ruling 04:59Z 12-14. Cropping a mark out of frame is ruled out too, so 3f40700c
    # moves here from the held list.
    # 6e8db409 = snowedin.cozy, its current master (video 1800-2400 s).
    "6e8db40948400c0936e99c621a73a32a09085b68d6a2d7a9d9eefd8b13c90728",
    # 117775dd = snowedin.cozy, earlier master (video 300-600 s).
    "117775dd342ca0f2771f2a68d9f4b3b04260a29d180659c49bfdfa21b1427de2",
    # c883570f = pen.pal3, earlier master (video 1100-1700 s).
    "c883570f6d72645c25f697658d870de09f31d80862265a42b880d44c8d247ae7",
    # 955966d5 = pen.pal3, earlier master (video 603-1083 s).
    "955966d55abbd3580575a5b1e9aae1234be1a5f01fafa5b765497e0981dd4bfb",
    # 69cc956f = pen.pal3, earlier master.
    "69cc956f2823a9fb2ef737b60d78c421b014f4c7d64ba7e6555857e4d7bfecb4",
    # 3f40700c = pen.pal3, earlier master.
    "3f40700c3b8515c40c83324c9cc4710a19d8be758d718ff359b56635378bdfb1",
    # lola-veill, YouTube viLVqF3ytHM: "Scenic Relaxation Films" mark at the bottom of every frame. These three waited on the owner's crop
    # decision; the answer is no cropping to hide a mark, so they are retired (lead 12-14 ruling).
    "4f287f3bdbc84810536675404541895ad89d4f98fa55441b4dba0dfafd576bcf",
    "df207359064e8f06aab8dc8bc893b1a3a99c0d8c100b611fa0f602c21ed2037c",
    "feb3c8b24a80723d346b62fc33880408474ca8f5dd52cdb04c62b0b5d77f45f7",
    # healing.in.the.hills and izzyfliessolo (owner ruling 12-14: footage another
    # channel marked is avoided, never cropped to hide the mark). These five were
    # held while that was decided. The crop leaves the mark out of their frames
    # (four checked by eye; d7a0a245's stored file could not be fetched).
    # YouTube Owz-bv6s6oM, channel "Nomadic Ambience":
    "53baa32e55ce5b3632d7f920b99558151cc97431c958771bc443b78914e5cc36",
    "9bae04e71f5159c1ecf340cb504df561b014a278ac386a17588ca170bfe1bb57",
    "d7a0a245d5da371217c132f403bed902ffc2dc836d0f2b062630a8c79d3102ca",
    "7511cfa8a719736ac2d3fda73495f63003c67303e1e2e80219d6258d5d8c3fa2",
    # YouTube a-8XiE7W7u4, "Beautiful World 4K & Film Music": a cropped copy of 8dfafbc2 above.
    "8752f50fb137ec50ffc04fef142730599d9adc737b733aa8b1c0b6b51b7a334b",
    # Every other master cut from a video where another channel's mark is in the
    # picture (lead 12-14 ruling). Each one's stretch of
    # the uncropped video was sampled and shows the mark, except where noted and
    # for Walking Viking (ruled on the whole video):
    # YouTube Owz-bv6s6oM, "Nomadic Ambience", bottom left:
    # 4e1ee5cb = healing.in.the.hills, 1790-2170 s.
    "4e1ee5cb7d34dfd473382fc51c2180b7b45a9aeab4495741ac5e79785a6ecaf0",
    # f341e499 = healing.in.the.hills, 120-599 s.
    "f341e4995bb7173d865eed59b3c18ac50e0c08a0f7fefe2233f5f26c6d6e55e5",
    # 1316ec4a and d9f9752e = healing.in.the.hills, 7.5 s pool clips. Their place
    # in the video is not known; the mark shows at all four places sampled.
    "1316ec4a1d7bd43ee8aacbe8485eae3bb922062c6add4f5818d2dccaa2481923",
    "d9f9752eee4c6c30095a35947ca31a1c66edcf9ef7c8a77f832943d389e34186",
    # 882ea386 = thingsleftunsaid52, 2520-3120 s.
    "882ea386ab19c1e1297068d1e71bfc6e9d147e63320c2ca91372b5c22a6879f0",
    # cd6988f8 = thingsleftunsaid52, 2520-3120 s.
    "cd6988f8dddb68faec4df2d924a8c62e06db8121430b18cf70d6a914caed2dbe",
    # YouTube KXkkKm4AwBg, "Nomadic Ambience", bottom left:
    # ea72b757 = lovenightwalks, 0-1519 s.
    "ea72b757093442f6a54d08aeedc3366c78b87de2b82a5daffbcac62192c6cb48",
    # 1486b7bd = fog.line72, 660-1260 s.
    "1486b7bd25343340d1d42f6483bfcdf1de074a841986892fd71c28bdc9fbda51",
    # YouTube LQuLAbG62vY, "Scenic Relaxation", bottom left:
    # 6f8e9a57 = ellie.dayze, 660-1260 s.
    "6f8e9a578b2d556fc04976179e009d63964e286f162f8388f2894c41b9791864",
    # e0ffaada = ellie.dayze, 60-660 s.
    "e0ffaadaf91481abe150ab3af0fab589476a2a3821f073b33838b610f22bca15",
    # YouTube LyHqZnwqYqo, "AdventureEveryDay", bottom left:
    # 067a25a7 = dashboardconfessions0, 1900-2500 s.
    "067a25a7f096ea099e5a705f38cdde07c3fd4bb463924da314055f34f99ad0a8",
    # 1472b2e2 = dashboardconfessions0, 1260-1870 s.
    "1472b2e22a8797a2f9f6a8e3a71c557dcf1e10109d7faf4088e58424d100a070",
    # 759101af = dashboardconfessions0, 612-1250 s.
    "759101af6ea673f9a1388d231def2b65f49fc7a03a641492e3ae88c4d11e0dd4",
    # 8785a4ea = dashboardconfessions0, 600-1260 s.
    "8785a4ea1a33e4bd1438f5023064037be6673f5e1cbe8a1bc35b142c2b54930d",
    # e02051a0 = dashboardconfessions0, 5789-6400 s.
    "e02051a0164e5b7a0f5be6ed33931658f5f308ad63c97ec507e402d25d99b7e1",
    # YouTube NR-EBbfqplM, a channel logo, bottom right:
    # 2129ed36 = friend.tech11, 1400-2000 s.
    "2129ed36828a401d9e73b25c548d016ead5c5c8427c9775bb66a7d335fb0a255",
    # 69681095 = friend.tech11, 0-600 s.
    "696810955160b6b634e80c71bc6f054c684e80118fe5d20823766bec32aba7a1",
    # f78294dc = friend.tech11, 700-1300 s.
    "f78294dc0cc29e9d076b0c0669ac84f96ff2369f4d1e1671fcf20501dfecac1b",
    # YouTube Zol5q17UFHE, "BushcraftImprovisation", top right:
    # 80ab0f4b = tinroof.lou, 60-660 s.
    "80ab0f4b80315b44169e11b3a23eb685e0fb7be1ffad949386b96e283f9e118f",
    # YouTube 2QOjh8-ggKY, "Walking Viking", the same video as 6eb9ef4a above:
    # 4de042dd = lovenightwalks.
    "4de042ddd5d0f6e3eaafc59d533238bdbd128ba36e7269bdd5871d8182851626",
    # 7c411311 = lovenightwalks.
    "7c41131175e4b244b6a67dec15e6f902b6b3645ea77715419491ef534bd1ba55",
    # 9fe8f933 = lovenightwalks.
    "9fe8f9335d685a2402e4287f862fff758d05bbf788d46853ce99058d8dcd4839",
    # stay.golden.ponyb4: other people's own films, with recognisable faces of
    # people who never agreed to be on our page (lead 12-14 ruling). No mark is
    # involved; the footage itself is what we avoid.
    # fe100ca0 = YouTube nDUJe33ojyk, a private home film.
    "fe100ca026342ca5f2192f52f4c6496f7a65d90b96ebe4ca476547018a83711c",
    # 11012025 = YouTube iP6E6ZqX9NQ, then TaHOfMxCYZA, joined in one file.
    "11012025b9db971dd139b5da7cc9e6924ff0d76cd0d99d3f3ddefcd95b6e44e1",
    # 1ae9e00d = YouTube TPtINdYoz3c.
    "1ae9e00d30d44c6a4ed606fbb539199cb39e9adb0c2a20476b970f3b49a49c84",
    # dohardthings80 (lead 12-14). 121d341d = YouTube ruGRqeuq1nI, a personal
    # gym vlog. 58f7de76 = YouTube D-EUNplrzCg, another channel's name on it.
    "121d341d6c304233253febbef4bd43feb6092dc234bf2ad025331af9149e8fae",
    "58f7de761bb01e332a731f7c5dad0675544638b981611c8ecdfd30e39aba184c",
    # head.spinz.mp3: YouTube -Era91hHjv0, another channel's logo on it.
    "04ba5432ce66c363413f7205c4f1ee69c048faac40ff08af2c97f68390cbf7cb",
    "5244c1cb3baa4cf074da9ff324580f1e9e842801981ba085b6c6c8ed350f2d31",
    # bluehour.kindling: YouTube mvsU37rRu3Q, another channel's name on it.
    "3c0dce51cc39f9d03cb701b80d90a5bd4aed56e7be40ea918cd8f093723760cd",
    # friend.tech11 (lead 12-14): YouTube Ic5dV0E-nw8, a walk through a city with
    # strangers close to the camera, one of them possibly a teenager.
    "a2f1587b763984cd078d2573172193c86673d7080e5b721754072681066b1cd3",
})

# Held masters: paused, not retired. Each one waits on the owner's decision.
# The Lab never cuts a held master, exactly like a retired one, but a held
# master is NOT refused at manifest parse time, so lifting a hold is one step:
# delete its line here. Kept apart from RETIRED_MASTER_SHAS on purpose.
# Empty since 12-14: every master that waited here is retired above.
HELD_MASTER_SHAS: frozenset[str] = frozenset()


class SourceDnaError(ValueError):
    pass


@dataclass(frozen=True)
class MasterSource:
    source_id: str
    sha256: str
    bytes: int
    filename: str
    mime_type: str
    storage_key: str
    duration_ms: int
    source_offset_ms: int
    provenance: dict[str, str | None]
    origin: dict[str, Any] | None = None
    role: str = "primary"
    grade_override: dict[str, float] | None = None


@dataclass(frozen=True)
class SourceDnaLibrary:
    library_id: str
    format_slug: str
    page_id: str
    masters: tuple[MasterSource, ...]
    sha256: str


def _nonblank(value: Any, maximum: int) -> bool:
    return isinstance(value, str) and value == value.strip() and 0 < len(value) <= maximum


def _https_or_null(value: Any) -> bool:
    if value is None:
        return True
    if not _nonblank(value, 2_048):
        return False
    parsed = urlparse(value)
    return parsed.scheme == "https" and bool(parsed.netloc)


def _storage_key(value: Any) -> bool:
    if not _nonblank(value, 500) or value.startswith("/"):
        return False
    path = PurePosixPath(value)
    return path.as_posix() == value and ".." not in path.parts and len(path.parts) > 1


def parse_source_dna_manifest(
    raw: bytes,
    expected_library_id: str | None = None,
    *,
    keep_retired_masters: bool = False,
) -> SourceDnaLibrary:
    """Parse one source-DNA library.

    A committed manifest (the default) may hold a retired master only as its
    single original primary. ``keep_retired_masters`` is for a library this
    repo does not own (a ShipStream page library): it may still list a retired
    master next to clean ones, and resolve_source_recipe and plan_source_cuts
    skip that master instead of the whole library going dark.
    """
    if not raw or len(raw) > MAX_MANIFEST_BYTES:
        raise SourceDnaError("source DNA manifest is empty or too large")
    try:
        value = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise SourceDnaError("source DNA manifest is not valid UTF-8 JSON") from error
    if not isinstance(value, dict) or set(value) != TOP_FIELDS or value.get("schema") != SCHEMA:
        raise SourceDnaError("source DNA manifest fields or schema are invalid")
    library_id = value.get("libraryId")
    format_slug = value.get("format")
    page_id = value.get("pageId")
    if not isinstance(library_id, str) or not TOKEN.fullmatch(library_id):
        raise SourceDnaError("source DNA libraryId is invalid")
    if expected_library_id is not None and library_id != expected_library_id:
        raise SourceDnaError("source DNA libraryId does not match its filename")
    if not isinstance(format_slug, str) or not TOKEN.fullmatch(format_slug):
        raise SourceDnaError("source DNA format is invalid")
    if not _nonblank(page_id, 128) or not re.fullmatch(r"[A-Za-z0-9._:-]+", page_id):
        raise SourceDnaError("source DNA pageId is invalid")
    rows = value.get("masters")
    if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_MASTERS:
        raise SourceDnaError("source DNA masters must be a non-empty bounded list")
    masters: list[MasterSource] = []
    source_ids: set[str] = set()
    hashes: set[str] = set()
    storage_keys: set[str] = set()
    for index, row in enumerate(rows):
        if not isinstance(row, dict) or set(row) - {"role", "gradeOverride", "origin"} != MASTER_FIELDS:
            raise SourceDnaError(f"source DNA masters[{index}] fields are invalid")
        role = row.get("role", "primary")
        if role not in MASTER_ROLES:
            raise SourceDnaError(f"source DNA masters[{index}].role is invalid")
        grade_override = _grade_override(row.get("gradeOverride"), role, index, page_id)
        source_id = row.get("sourceId")
        sha256 = row.get("sha256")
        byte_count = row.get("bytes")
        filename = row.get("filename")
        mime_type = row.get("mimeType")
        storage_key = row.get("storageKey")
        duration_ms = row.get("durationMs")
        source_offset_ms = row.get("sourceOffsetMs")
        provenance = row.get("provenance")
        origin = row.get("origin")
        if not isinstance(source_id, str) or not TOKEN.fullmatch(source_id) or source_id in source_ids:
            raise SourceDnaError(f"source DNA masters[{index}].sourceId is invalid or duplicated")
        if not isinstance(sha256, str) or not SHA256.fullmatch(sha256) or sha256 in hashes:
            raise SourceDnaError(f"source DNA masters[{index}].sha256 is invalid or duplicated")
        if isinstance(byte_count, bool) or not isinstance(byte_count, int) or not 1 <= byte_count <= MAX_SOURCE_BYTES:
            raise SourceDnaError(f"source DNA masters[{index}].bytes is invalid")
        if not isinstance(filename, str) or not FILENAME.fullmatch(filename) or Path(filename).name != filename:
            raise SourceDnaError(f"source DNA masters[{index}].filename is invalid")
        if mime_type not in MIME_TYPES or not _storage_key(storage_key) or storage_key in storage_keys:
            raise SourceDnaError(f"source DNA masters[{index}] media identity is invalid or duplicated")
        if isinstance(duration_ms, bool) or not isinstance(duration_ms, int) or not 1 <= duration_ms <= MAX_DURATION_MS:
            raise SourceDnaError(f"source DNA masters[{index}].durationMs is invalid")
        if (
            isinstance(source_offset_ms, bool)
            or not isinstance(source_offset_ms, int)
            or not 0 <= source_offset_ms <= MAX_DURATION_MS
            or source_offset_ms + duration_ms > MAX_DURATION_MS
        ):
            raise SourceDnaError(f"source DNA masters[{index}].sourceOffsetMs is invalid")
        if not isinstance(provenance, dict) or set(provenance) != PROVENANCE_FIELDS:
            raise SourceDnaError(f"source DNA masters[{index}].provenance fields are invalid")
        if not _https_or_null(provenance.get("sourceUrl")) \
                or not _nonblank(provenance.get("acquiredAt"), 100) \
                or not _nonblank(provenance.get("authority"), 500):
            raise SourceDnaError(f"source DNA masters[{index}].provenance is incomplete")
        origin = _origin(origin, duration_ms, source_offset_ms, index)
        source_ids.add(source_id)
        hashes.add(sha256)
        storage_keys.add(storage_key)
        masters.append(MasterSource(
            source_id, sha256, byte_count, filename, mime_type, storage_key,
            duration_ms, source_offset_ms, dict(provenance), origin, role, grade_override,
        ))
    if [item.source_id for item in masters] != sorted(source_ids):
        raise SourceDnaError("source DNA masters must be sorted by sourceId")
    if not any(item.role == "primary" for item in masters):
        raise SourceDnaError("source DNA library needs at least one primary master")
    for master in masters:
        if (
            not keep_retired_masters
            and master.sha256 in RETIRED_MASTER_SHAS
            and (master.role == "backup" or len(masters) != 1)
        ):
            raise SourceDnaError(
                f"source DNA master {master.sha256} is retired; it may only remain as a "
                "library's single original primary, never as a backup or an added master"
            )
    return SourceDnaLibrary(
        library_id=library_id,
        format_slug=format_slug,
        page_id=page_id,
        masters=tuple(masters),
        sha256=_primary_version(value, raw),
    )


def _origin(
    value: Any, duration_ms: int, source_offset_ms: int, index: int,
) -> dict[str, Any] | None:
    """The upstream origin of a master: its id and the window it claims on it.

    Optional because legacy libraries predate origin recording; when present it
    must name the origin id and a window whose length is the master duration and
    whose start equals the already-projected ``sourceOffsetMs``.
    """
    if value is None:
        return None
    if not isinstance(value, dict) or set(value) != ORIGIN_FIELDS:
        raise SourceDnaError(f"source DNA masters[{index}].origin fields are invalid")
    origin_source_id = value.get("originSourceId")
    start_ms = value.get("originStartMs")
    end_ms = value.get("originEndMs")
    if not _nonblank(origin_source_id, 100):
        raise SourceDnaError(f"source DNA masters[{index}].origin.originSourceId is invalid")
    if (
        isinstance(start_ms, bool)
        or not isinstance(start_ms, int)
        or isinstance(end_ms, bool)
        or not isinstance(end_ms, int)
        or not 0 <= start_ms < end_ms <= MAX_DURATION_MS
    ):
        raise SourceDnaError(f"source DNA masters[{index}].origin window is invalid")
    if end_ms - start_ms != duration_ms:
        raise SourceDnaError(f"source DNA masters[{index}].origin window does not match media duration")
    if start_ms != source_offset_ms:
        raise SourceDnaError(f"source DNA masters[{index}].origin start does not match sourceOffsetMs")
    return {"originSourceId": origin_source_id, "originStartMs": start_ms, "originEndMs": end_ms}


def _grade_override(value: Any, role: str, index: int, page_id: str) -> dict[str, float] | None:
    if value is None:
        return None
    # Applied only where cuts vary (services/clip_variation.py), so a declared
    # grade on any other page would be silently ignored: refuse it instead.
    from services.clip_variation import varies_clips
    if not varies_clips(page_id):
        raise SourceDnaError(f"source DNA masters[{index}].gradeOverride is only allowed on a clip-varying page")
    if (role != "backup" or not isinstance(value, dict) or not value
            or set(value) - set(GRADE_OVERRIDE_BOUNDS)
            or any(isinstance(item, bool) or not isinstance(item, (int, float))
                   or not GRADE_OVERRIDE_BOUNDS[name][0] <= item <= GRADE_OVERRIDE_BOUNDS[name][1]
                   for name, item in value.items())):
        raise SourceDnaError(f"source DNA masters[{index}].gradeOverride must be a backup's brightness from 0.4 to 1.0")
    return {name: float(item) for name, item in value.items()}


def _primary_version(value: dict, raw: bytes) -> str:
    """The library version, pinned to its primary masters only.

    Adding or removing a backup must not move the version: the Worker binds a
    page's clips and planned posts to it (pageSourceLockstep), so a moved
    version would read every current clip as an old source. A library with no
    backup hashes its exact bytes, as before; one with backups hashes the same
    canonical form (sorted keys, compact, trailing newline: the registry's own
    format) with the backups and every role key left out.

    ``origin`` is likewise identity-free: it names upstream footage that does
    not change which bytes a master is, so recording it (or dropping it) must
    not move the version. An origin-bearing library with no role keys is the
    ShipStream projection shape: hash its pre-origin compact byte identity so
    the version is unchanged from before origin recording.
    """
    rows = value["masters"]
    has_role_key = any("role" in row for row in rows)
    has_origin = any("origin" in row for row in rows)
    if not has_role_key and not has_origin:
        return hashlib.sha256(raw).hexdigest()
    primary = {**value, "masters": [
        {key: item for key, item in row.items() if key not in ("role", "origin")}
        for row in rows if row.get("role", "primary") == "primary"
    ]}
    canonical = json.dumps(
        primary, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
    )
    if has_role_key:
        canonical += "\n"
    return hashlib.sha256(canonical.encode()).hexdigest()


def load_source_dna_library(library_id: str) -> SourceDnaLibrary:
    if not isinstance(library_id, str) or not TOKEN.fullmatch(library_id):
        raise SourceDnaError("source DNA libraryId is invalid")
    try:
        raw = (MANIFEST_DIR / f"{library_id}.json").read_bytes()
    except OSError as error:
        raise SourceDnaError("source DNA library is unavailable") from error
    return parse_source_dna_manifest(raw, library_id)


def source_dna_catalog_hash() -> str:
    """Hash the complete valid master registry, including page scope."""
    rows: list[str] = []
    for path in sorted(MANIFEST_DIR.glob("*.json")):
        try:
            library = parse_source_dna_manifest(path.read_bytes(), path.stem)
        except (OSError, SourceDnaError):
            continue
        rows.append(f"{library.library_id}:{library.sha256}")
    return hashlib.sha256("\n".join(rows).encode()).hexdigest()


def source_dna_master_hashes() -> set[str]:
    """Every master SHA named by a locally-registered source DNA manifest.

    The ``_source_dna`` byte cache pins these files so a currently-registered
    master never has to be re-downloaded. A master that drops out of every
    local manifest (replaced by a later revision) is evictable once no active
    job references it. ShipStream manifests are fetched over the network and
    are deliberately not walked here: their masters are still pinned by any
    active job's ``sourceCuts``, and a network read must never gate eviction.
    """
    hashes: set[str] = set()
    for path in sorted(MANIFEST_DIR.glob("*.json")):
        try:
            library = parse_source_dna_manifest(path.read_bytes(), path.stem)
        except (OSError, SourceDnaError):
            continue
        hashes.update(master.sha256 for master in library.masters)
    return hashes
