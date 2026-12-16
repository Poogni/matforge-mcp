"""Fix-ups for Material Maker's Unity export profiles (Unity/3D, Unity/URP, Unity/HDRP).

Material Maker's templates for these profiles have several problems:

* data maps (metal/smoothness, mask map, occlusion, height) get ``sRGBTexture: 1``, so Unity
  gamma-decodes values that are linear;
* the .meta templates are indented with tabs, and the normal map's settings are flattened
  to the wrong YAML level;
* the URP .mat has ``_Smoothness: <roughness>)``, which is roughness, not smoothness, plus a
  stray bracket and a mis-indented ``_MetallicGlossMap`` entry;
* every profile enables normal, parallax/height and metallic-map keywords whether or not the
  map was exported.

After Material Maker writes its files, this module rewrites them:

* .meta files written by this export, or still in Material Maker's broken form, are replaced
  with clean ones that keep the same GUID;
* .meta files Unity has already re-saved only get their colour space and texture type fixed;
* .mat files are patched in place: keywords and scalar values are derived from what is
  connected to the Material node.

Files the user has edited in Unity (a .mat without Material Maker's signature) are left alone.
"""

from __future__ import annotations

import re
import struct
import uuid
from pathlib import Path

# suffix -> (Material inputs that produce it, sRGB?, Unity texture type: 0 default, 1 normal map)
TEXTURES = {
    "Unity/3D": {
        "albedo": (("albedo_tex",), True, 0),
        "metal_smoothness": (("roughness_tex", "metallic_tex"), False, 0),
        "normal": (("normal_tex",), False, 1),
        "height": (("depth_tex",), False, 0),
        "occlusion": (("ao_tex",), False, 0),
        "emission": (("emission_tex",), True, 0),
    },
    "Unity/HDRP": {
        "albedo": (("albedo_tex",), True, 0),
        "maskmap": (("ao_tex", "roughness_tex", "metallic_tex"), False, 0),
        "normal": (("normal_tex",), False, 1),
        "height": (("depth_tex",), False, 0),
        "emission": (("emission_tex",), True, 0),
    },
}
TEXTURES["Unity/URP"] = TEXTURES["Unity/3D"]

META_TEMPLATE = """fileFormatVersion: 2
guid: {guid}
TextureImporter:
  internalIDToNameTable: []
  externalObjects: {{}}
  serializedVersion: 10
  mipmaps:
    mipMapMode: 0
    enableMipMap: 1
    sRGBTexture: {srgb}
    linearTexture: 0
    fadeOut: 0
    borderMipMap: 0
    mipMapsPreserveCoverage: 0
    alphaTestReferenceValue: 0.5
    mipMapFadeDistanceStart: 1
    mipMapFadeDistanceEnd: 3
  bumpmap:
    convertToNormalMap: 0
    externalNormalMap: 0
    heightScale: 0.25
    normalMapFilter: 0
  isReadable: 0
  streamingMipmaps: 0
  streamingMipmapsPriority: 0
  grayScaleToAlpha: 0
  generateCubemap: 6
  cubemapConvolution: 0
  seamlessCubemap: 0
  textureFormat: 1
  maxTextureSize: {max_size}
  textureSettings:
    serializedVersion: 2
    filterMode: 1
    aniso: 1
    mipBias: 0
    wrapU: 0
    wrapV: 0
    wrapW: 0
  nPOTScale: 1
  lightmap: 0
  compressionQuality: 50
  alphaUsage: 1
  alphaIsTransparency: 0
  textureType: {texture_type}
  textureShape: 1
  singleChannelComponent: 0
  maxTextureSizeSet: 0
  compressionQualitySet: 0
  textureFormatSet: 0
  platformSettings:
  - serializedVersion: 3
    buildTarget: DefaultTexturePlatform
    maxTextureSize: {max_size}
    resizeAlgorithm: 0
    textureFormat: -1
    textureCompression: 1
    compressionQuality: 50
    crunchedCompression: 0
    allowsAlphaSplitting: 0
    overridden: 0
    androidETC2FallbackOverride: 0
  spriteSheet:
    serializedVersion: 2
    sprites: []
    outline: []
    physicsShape: []
    bones: []
    spriteID:
    internalID: 0
    vertices: []
    indices:
    edges: []
    weights: []
    secondaryTextures: []
  spritePackingTag:
  pSDRemoveMatte: 0
  pSDShowRemoveMatteOption: 0
  userData:
  assetBundleName:
  assetBundleVariant:
"""


def _num(params: dict, name: str, default: float) -> float:
    v = params.get(name, default)
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _color(params: dict, name: str) -> tuple[float, float, float, float]:
    v = params.get(name)
    if isinstance(v, dict) and "r" in v:
        return (float(v.get("r", 1)), float(v.get("g", 1)), float(v.get("b", 1)), float(v.get("a", 1)))
    if isinstance(v, str) and v.startswith("#") and len(v) in (7, 9):
        h = v[1:]
        rgba = [int(h[i:i + 2], 16) / 255 for i in range(0, len(h), 2)]
        return tuple(rgba + [1.0] * (4 - len(rgba)))  # type: ignore[return-value]
    return (1.0, 1.0, 1.0, 1.0)


def _fmt(x: float) -> str:
    return f"{x:.6g}"


def _png_size(path: Path) -> int:
    try:
        with open(path, "rb") as f:
            head = f.read(24)
        w, h = struct.unpack(">II", head[16:24])
        return max(w, h)
    except (OSError, struct.error):
        return 2048


def _looks_like_mm_meta(text: str) -> bool:
    # Material Maker's templates: tab indentation, or the normal map's flattened mipmaps block.
    return "\t" in text or re.search(r"\n  mipmaps:\n  mipMapMode:", text) is not None


def _fix_meta(meta: Path, png: Path, srgb: bool, texture_type: int, created_now: bool) -> str:
    text = meta.read_text(encoding="utf-8", errors="replace") if meta.exists() else ""
    guid_match = re.search(r"^guid:\s*([0-9a-fA-F]{32})", text, re.M)
    guid = guid_match.group(1) if guid_match else uuid.uuid4().hex
    if created_now or not text or _looks_like_mm_meta(text):
        max_size = max(2048, 1 << (_png_size(png) - 1).bit_length())
        meta.write_text(META_TEMPLATE.format(guid=guid, srgb=int(srgb), texture_type=texture_type,
                                             max_size=min(max_size, 16384)), encoding="utf-8", newline="\n")
        return "rewritten"
    # Unity has re-saved this file: only correct the colour space and the texture type.
    new = re.sub(r"(\n\s+sRGBTexture:\s*)\d", lambda m: m.group(1) + str(int(srgb)), text, count=1)
    new = re.sub(r"(\n  textureType:\s*)\d+", lambda m: m.group(1) + str(texture_type), new, count=1)
    if new != text:
        meta.write_text(new, encoding="utf-8", newline="\n")
        return "patched"
    return "ok"


def _set_float(text: str, name: str, value: float) -> str:
    return re.sub(rf"(\n\s*- {re.escape(name)}:)[^\n]*", lambda m: f"{m.group(1)} {_fmt(value)}", text)


def _set_color(text: str, name: str, rgba: tuple) -> str:
    r, g, b, a = (_fmt(c) for c in rgba)
    return re.sub(rf"(\n\s*- {re.escape(name)}:)[^\n]*", lambda m: f"{m.group(1)} {{r: {r}, g: {g}, b: {b}, a: {a}}}", text)


def _set_keywords(text: str, keywords: list[str]) -> str:
    # Newer Unity: list under m_ValidKeywords. Older: space-separated m_ShaderKeywords.
    if re.search(r"\n  m_ValidKeywords:", text):
        block = "".join(f"\n  - {k}" for k in keywords) if keywords else " []"
        text = re.sub(r"\n  m_ValidKeywords:(?: \[\])?(?:\n  - [^\n]*)*", "\n  m_ValidKeywords:" + block, text)
    if re.search(r"\n  m_ShaderKeywords:", text):
        text = re.sub(r"(\n  m_ShaderKeywords:)[^\n]*", lambda m: m.group(1) + (" " + " ".join(keywords) if keywords else ""), text)
    return text


# .mat texture slot -> exported texture suffix
SLOTS = {
    "_BaseMap": "albedo", "_MainTex": "albedo", "_BaseColorMap": "albedo",
    "_MetallicGlossMap": "metal_smoothness", "_MaskMap": "maskmap",
    "_BumpMap": "normal", "_NormalMap": "normal",
    "_ParallaxMap": "height", "_HeightMap": "height",
    "_OcclusionMap": "occlusion",
    "_EmissionMap": "emission", "_EmissiveColorMap": "emission",
}


def _relink(text: str, guids: dict[str, str]) -> str:
    """Point each texture slot at the GUID in its texture's .meta (Material Maker invents new
    GUIDs for the .mat even when it kept existing .meta files)."""
    def fix(m: re.Match) -> str:
        suffix = SLOTS.get(m.group(2))
        if suffix in guids:
            return f"{m.group(1)}{guids[suffix]}"
        return m.group(0)
    return re.sub(r"(\n\s*- (_\w+):\n\s*m_Texture: \{fileID: 2800000, guid: )([0-9a-fA-F]{32})", fix, text)


def _looks_like_mm_mat(text: str) -> bool:
    return bool(re.search(r"- _Smoothness: [^\n]*\)\s*\n", text) or re.search(r"\n {5}- _\w+:", text))


def _fix_mat(mat: Path, profile: str, connected: set[str], params: dict, guids: dict[str, str]) -> str:
    text = mat.read_text(encoding="utf-8", errors="replace")
    t = text.replace("\t", "    ")
    t = re.sub(r"\n {5}(- _\w+:)", r"\n    \1", t)  # stray 5-space list entries
    t = _relink(t, guids)
    roughness = _num(params, "roughness", 1.0)
    metallic = _num(params, "metallic", 0.0)
    smoothness = max(0.0, min(1.0, 1.0 - roughness))
    albedo = _color(params, "albedo_color")
    has = connected.__contains__
    metal_map = has("roughness_tex") or has("metallic_tex")

    if profile == "Unity/URP":
        kw = []
        if has("normal_tex"): kw.append("_NORMALMAP")
        if has("depth_tex"): kw.append("_PARALLAXMAP")
        if metal_map: kw.append("_METALLICSPECGLOSSMAP")
        if has("ao_tex"): kw.append("_OCCLUSIONMAP")
        if has("emission_tex"): kw.append("_EMISSION")
        t = _set_keywords(t, kw)
        # URP Lit: with a metallic map, smoothness = map alpha * _Smoothness.
        t = _set_float(t, "_Smoothness", 1.0 if metal_map else smoothness)
        t = _set_float(t, "_Glossiness", 1.0 if metal_map else smoothness)
        t = _set_float(t, "_GlossMapScale", 1.0)
        t = _set_float(t, "_Metallic", metallic)
        t = _set_color(t, "_BaseColor", albedo)
        t = _set_color(t, "_Color", albedo)
    elif profile == "Unity/3D":
        kw = []
        if metal_map: kw.append("_METALLICGLOSSMAP")
        if has("normal_tex"): kw.append("_NORMALMAP")
        if has("depth_tex"): kw.append("_PARALLAXMAP")
        if has("emission_tex"): kw.append("_EMISSION")
        t = _set_keywords(t, kw)
        # Standard shader: _Glossiness without a map, _GlossMapScale scales the map's alpha.
        t = _set_float(t, "_Glossiness", smoothness)
        t = _set_float(t, "_GlossMapScale", 1.0)
        t = _set_float(t, "_Metallic", metallic)
        t = _set_color(t, "_Color", albedo)
    elif profile == "Unity/HDRP":
        mask = has("ao_tex") or metal_map
        kw = ["_NORMALMAP_TANGENT_SPACE"]
        if has("normal_tex"): kw.append("_NORMALMAP")
        if has("depth_tex"):
            kw += ["_HEIGHTMAP", "_PIXEL_DISPLACEMENT", "_PIXEL_DISPLACEMENT_LOCK_OBJECT_SCALE",
                   "_DISPLACEMENT_LOCK_TILING_SCALE"]
        if mask: kw.append("_MASKMAP")
        if has("emission_tex"): kw.append("_EMISSIVE_COLOR_MAP")
        t = _set_keywords(t, kw)
        if not mask:
            t = _set_float(t, "_Smoothness", smoothness)
        if not has("depth_tex"):
            t = _set_float(t, "_DisplacementMode", 0)
        t = _set_float(t, "_Metallic", metallic)
        t = _set_color(t, "_BaseColor", albedo)
    if t != text:
        mat.write_text(t, encoding="utf-8", newline="\n")
        return "patched"
    return "ok"


def postprocess(profile: str, output_dir: str, name: str, result: dict, replace_engine_files: bool) -> dict:
    """Repair the Unity files of one export. Returns a summary of what was changed."""
    if profile not in TEXTURES:
        return {}
    out = Path(output_dir)
    new_files = {Path(f).name for f in result.get("new_files", [])}
    material = result.get("material") or {}
    connected = set(material.get("connected") or [])
    params = material.get("parameters") or {}
    report: dict[str, str] = {}
    guids: dict[str, str] = {}
    for suffix, (inputs, srgb, texture_type) in TEXTURES[profile].items():
        png = out / f"{name}_{suffix}.png"
        meta = out / f"{name}_{suffix}.png.meta"
        if not png.exists() or not any(i in connected for i in inputs):
            continue
        report[meta.name] = _fix_meta(meta, png, srgb, texture_type,
                                      created_now=meta.name in new_files or replace_engine_files)
        m = re.search(r"^guid:\s*([0-9a-fA-F]{32})", meta.read_text(encoding="utf-8"), re.M)
        if m:
            guids[suffix] = m.group(1)
    mat = out / f"{name}.mat"
    if mat.exists():
        text = mat.read_text(encoding="utf-8", errors="replace")
        if mat.name in new_files or replace_engine_files or _looks_like_mm_mat(text):
            report[mat.name] = _fix_mat(mat, profile, connected, params, guids)
        else:
            report[mat.name] = "kept (edited in Unity; pass replace_engine_files=True to regenerate)"
    return report
