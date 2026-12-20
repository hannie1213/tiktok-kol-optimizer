"""Match marketplace profiles and analytics by stable workspace identifiers.

Only a marketplace import can add a creator. Updating measured attributes never
replaces a merchant's negotiated rate, fit score, rating or local campaign data.
"""
from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal
import re

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from backend import billing, crud, repo
from backend.db import Kol, KolSnapshot, SessionLocal, Tenant


CREATOR_TEMPLATE = [{
    "handle": "lumio_example_my", "name": "Example Creator", "country": "MY", "category": "beauty",
    "followers": 50000, "engagement_rate": "3.5%", "avg_views": 12000, "avg_likes": 420,
    "gender_ratio": "65%", "age_group": "18-24",
}]
ANALYTICS_TEMPLATE = [{
    "handle": "lumio_example_my", "followers": 51500, "engagement_rate": "4%",
    "avg_views": 14200, "avg_likes": 568, "gender_ratio": "68%", "age_group": "18-24",
}]

# The manual importer treats handles as display names. Synchronization must
# instead match an account exactly, never by nickname or a third party's "id".
_ALIASES = {
    **crud._ALIAS_TO_FIELD,
    **dict.fromkeys(("handle", "account", "username", "user_name", "creator_handle",
                     "creator_username", "tiktok_handle", "unique_id"), "handle"),
    "达人账号": "handle", "达人用户名": "handle", "用户名": "handle", "账号": "handle",
    "达人主页": "tiktok_url", "主页链接": "tiktok_url", "主页网址": "tiktok_url",
    "达人名称": "name", "昵称": "name", "达人昵称": "name", "姓名": "name",
    "国家": "country", "市场": "country", "地区": "country", "国家/地区": "country",
    "品类": "category", "商品品类": "category", "类目": "category", "分类": "category",
    "粉丝数": "followers", "粉丝量": "followers", "粉丝": "followers",
    "互动率": "engagement_rate", "平均互动率": "engagement_rate",
    "平均播放量": "avg_views", "场均播放量": "avg_views", "平均点赞数": "avg_likes",
    "女性占比": "gender_ratio", "女性粉丝占比": "gender_ratio", "年龄段": "age_group",
    "成本": "cost", "报价": "cost", "佣金率": "commission_rate", "契合度": "fit_score",
    "投放形式": "content_type", "带货方式": "content_type",
}
_COUNTRIES = {"马来西亚": "MY", "印尼": "ID", "印度尼西亚": "ID", "泰国": "TH",
              "菲律宾": "PH", "新加坡": "SG", "越南": "VN"}
_CATEGORIES = {
    "美妆": "beauty", "美妆个护": "beauty", "个护清洁": "personal_care",
    "服饰": "fashion", "服饰生活": "fashion", "女装": "womenswear", "男装": "menswear",
    "童装": "kids_fashion", "穆斯林时尚": "muslim_fashion", "时尚配件": "accessories",
    "鞋靴": "shoes", "箱包": "bags", "珠宝腕表": "jewelry", "手机数码": "electronics",
    "电脑办公": "computers", "家用电器": "appliances", "家居生活": "home", "家具": "furniture",
    "家纺布艺": "textiles", "厨房用品": "kitchen", "五金工具": "tools", "母婴用品": "mother_baby",
    "玩具爱好": "toys", "图书文具": "stationery", "食品饮料": "food", "快消品": "fmcg",
    "日用百货": "fmcg", "保健健康": "health", "运动户外": "sports_outdoor",
    "宠物用品": "pet", "汽车配件": "automotive",
}
_FORMATS = {"直播": "live", "直播带货": "live", "短视频": "video", "双栖": "both"}
_METRICS = {"followers", "engagement_rate", "avg_views", "avg_likes", "gender_ratio", "age_group"}
_HANDLE = r"[A-Za-z0-9._-]{2,64}"
_PROFILE = re.compile(rf"(?:https?://)?(?:(?:www|m)\.)?tiktok\.com/@({_HANDLE})/?(?:[?#].*)?", re.I)
_NUMBER = re.compile(r"((?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)?|\.[0-9]+)\s*([kKmMbB万亿%％]?)")


def _normalize(raw: dict) -> dict:
    if not isinstance(raw, dict):
        raise ValueError("expected an object")
    out = {}
    for key, value in raw.items():
        if value is None or (isinstance(value, str) and not value.strip()):
            continue
        label = str(key).strip().lstrip("\ufeff")
        norm = crud._norm_header(label)
        field = _ALIASES.get(label, _ALIASES.get(norm, norm))
        if field not in crud.KOLCreate.model_fields and field not in {"kol_id", "handle"}:
            continue
        if field in out:
            raise ValueError(f"duplicate column {field}")
        if isinstance(value, bool) or not isinstance(value, (str, int, float)):
            raise ValueError(f"invalid {field}")
        val = str(value).strip()
        if len(val) > 512 or "\x00" in val:
            raise ValueError(f"invalid {field}")
        out[field] = val
    return out


def _numeric(field: str, value: str):
    """Validate before converting. Never turn arbitrary text into a metric."""
    if field == "cost":
        value = value.removeprefix("USD").removeprefix("$").strip()
    match = _NUMBER.fullmatch(value)
    if not match or len(value) > 24:
        raise ValueError(f"invalid {field}")
    digits, unit = match.groups()
    n = Decimal(digits.replace(",", ""))
    if field in {"engagement_rate", "gender_ratio", "fit_score", "commission_rate"}:
        if unit not in ("", "%", "％") or n > 100:
            raise ValueError(f"invalid {field} (use a fraction or percentage)")
        return round(float(n / 100 if unit or n > 1 else n), 4)
    if unit in ("%", "％"):
        raise ValueError(f"invalid {field}")
    n *= {"k": 1000, "m": 1000000, "b": 1000000000, "万": 10000, "亿": 100000000}.get(unit.lower(), 1)
    if n > 2147483647 or (field != "cost" and n != int(n)):
        raise ValueError(f"invalid {field}")
    return float(round(n, 2)) if field == "cost" else int(n)


def _profile(value: str) -> str:
    match = _PROFILE.fullmatch((value or "").strip())
    return match[1].lower() if match else ""


def _target(row, by_id, by_handle):
    handle = row.get("handle", "").removeprefix("@").lower()
    if "handle" in row and not re.fullmatch(_HANDLE, handle):
        raise ValueError("invalid handle")
    if "tiktok_url" in row:
        account = _profile(row["tiktok_url"])
        if not account or (handle and handle != account):
            raise ValueError("invalid or conflicting TikTok profile URL")
        handle = account
    if "kol_id" in row:
        if not re.fullmatch(r"[0-9]{1,10}", row["kol_id"]):
            raise ValueError("invalid kol_id")
        target = by_id.get(int(row["kol_id"]))
        if not target:
            raise ValueError("kol_id was not found in this workspace")
        if handle and _profile(target.tiktok_url) != handle:
            raise ValueError("kol_id and profile do not match")
        return target, handle
    if not handle:
        raise ValueError("supply a handle, profile_url or kol_id")
    matches = by_handle.get(handle, [])
    if len(matches) > 1:
        raise ValueError("multiple creators use this handle, specify kol_id")
    return (matches[0] if matches else None), handle


def _metrics(row):
    metrics = {k: _numeric(k, row[k]) for k in _METRICS - {"age_group"} if k in row}
    if "age_group" in row:
        if len(row["age_group"]) > 16:
            raise ValueError("age_group must be at most 16 characters")
        metrics["age_group"] = row["age_group"]
    return metrics


def _new_creator(row, handle, metrics):
    for key in ("country", "category", "followers", "engagement_rate"):
        if key not in row:
            raise ValueError(f"missing {key} for a new creator")
    name = row.get("name", handle)
    if len(name) > 255:
        raise ValueError("name must be at most 255 characters")
    country, category = row["country"], row["category"]
    fmt = row.get("content_type", "both")
    terms = {k: _numeric(k, row[k]) for k in ("cost", "fit_score", "commission_rate") if k in row}
    try:
        creator = crud.KOLCreate(
            name=name, tiktok_url=f"https://www.tiktok.com/@{handle}",
            country=_COUNTRIES.get(country) or crud._COUNTRY_NAME_TO_CODE.get(crud._norm_header(country), ""),
            category=_CATEGORIES.get(category) or crud._CATEGORY_SYNONYMS.get(crud._norm_header(category), category),
            content_type=_FORMATS.get(fmt) or crud._CONTENT_TYPE_SYNONYMS.get(crud._norm_header(fmt), fmt),
            **metrics, **terms,
        )
    except ValidationError as exc:
        raise ValueError(f"invalid {exc.errors()[0]['loc'][0]}") from None
    record = crud._auto_fill(creator.model_dump())
    record["source"] = "tiktok_creator"
    record["cost_estimated"] = not creator.cost
    if not creator.cost:
        record["cost"] = crud._estimate_cost(creator.followers)
    return record


def sync(tenant_id: str, source: str, rows: list[dict], *, preview: bool) -> dict:
    """Plan the whole batch first, then commit creators and history together."""
    if source not in ("tiktok_creator", "third_party") or not rows:
        raise HTTPException(422, "Choose a creator data source and supply at least one row.")
    result = {"created": 0, "updated": 0, "unchanged": 0, "sample": []}
    try:
        with repo._write_lock, SessionLocal.begin() as session:
            # Serialize competing syncs for the same library, even if it is empty.
            scope = select(Tenant.id).where(Tenant.id == tenant_id)
            if not session.scalar(scope if preview else scope.with_for_update()):
                raise HTTPException(404, "Workspace not found")
            query = select(Kol).where(Kol.tenant_id == tenant_id)
            existing = session.scalars(query if preview else query.with_for_update()).all()
            by_id = {k.kol_id: k for k in existing}
            by_handle = defaultdict(list)
            for creator in existing:
                if handle := _profile(creator.tiktok_url):
                    by_handle[handle].append(creator)

            seen, additions, updates = set(), [], []
            for n, raw in enumerate(rows, 1):
                try:
                    row = _normalize(raw)
                    target, handle = _target(row, by_id, by_handle)
                    identity = target.kol_id if target else handle
                    if identity in seen:
                        raise ValueError("duplicate creator in batch")
                    seen.add(identity)
                    metrics = _metrics(row)
                    if target is None:
                        if source == "third_party":
                            raise ValueError("creator not found, add to the library first")
                        record = _new_creator(row, handle, metrics)
                        additions.append(record)
                        action, name = "create", record["name"]
                        result["created"] += 1
                    else:
                        if not metrics:
                            raise ValueError("provide creator metrics to update")
                        name = target.name
                        if any(getattr(target, k) != v for k, v in metrics.items()):
                            updates.append((target, metrics))
                            action = "update"
                            result["updated"] += 1
                        else:
                            action = "unchanged"
                            result["unchanged"] += 1
                    if len(result["sample"]) < 5:
                        result["sample"].append({"name": name, "action": action})
                except ValueError as exc:
                    raise HTTPException(422, f"Row {n}: {exc}") from None

            if additions:
                billing.check_creator_capacity(tenant_id, adding=len(additions))
            if preview:
                return result

            for kol_id, record in enumerate(additions, max(by_id, default=0) + 1):
                session.add(Kol(tenant_id=tenant_id, kol_id=kol_id, **repo._dict_to_row_fields(record)))
            stamp = datetime.now(timezone.utc).replace(tzinfo=None).isoformat()
            for target, metrics in updates:
                previous = {key: getattr(target, key) for key in crud._SNAPSHOT_FIELDS
                            if getattr(target, key) is not None}
                session.add(KolSnapshot(tenant_id=tenant_id, kol_id=target.kol_id,
                                        recorded_at=stamp, metrics=previous))
                for field, value in metrics.items():
                    setattr(target, field, value)
    except IntegrityError:
        raise HTTPException(409, "The library changed during sync. Refresh and retry.") from None
    return result
