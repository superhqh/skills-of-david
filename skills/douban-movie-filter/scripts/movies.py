"""Read-only Douban Scout film discovery. Python 3.10+, standard library."""
import argparse
import csv
import io
import json
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

API = "https://douban-scout.kfstorm.com/api/movies"
WESTERN_REGIONS = (
    "美国,加拿大,英国,法国,德国,意大利,西班牙,葡萄牙,荷兰,比利时,卢森堡,爱尔兰,奥地利,瑞士,"
    "瑞典,挪威,丹麦,芬兰,冰岛,法罗群岛,波兰,捷克,斯洛伐克,匈牙利,希腊,罗马尼亚,保加利亚,"
    "爱沙尼亚,拉脱维亚,立陶宛,俄罗斯,乌克兰,白俄罗斯,摩尔多瓦,克罗地亚,斯洛文尼亚,塞尔维亚,"
    "波黑,波斯尼亚和黑塞哥维那,黑山,北马其顿,马其顿,阿尔巴尼亚,科索沃,马耳他,塞浦路斯,"
    "摩纳哥,列支敦士登,圣马力诺,安道尔,梵蒂冈,苏联,西德,东德,南斯拉夫,捷克斯洛伐克,塞黑"
).split(",")


def tags(value):
    return list(dict.fromkeys(x.strip() for x in re.split("[,，、]", value) if x.strip()))


def region_tags(value):
    return list(dict.fromkeys(region for tag in tags(value)
                              for region in (WESTERN_REGIONS if tag == "欧美" else [tag])))


def arguments(argv=None):
    p = argparse.ArgumentParser(description="豆瓣电影组合筛选，默认按评分降序，只返回电影。")
    for name in ("genres", "any-genres", "exclude-genres", "regions", "exclude-regions"):
        regions = name.endswith("regions")
        p.add_argument("--" + name, type=region_tags if regions else tags, default=[],
                       help="用中英文逗号分隔" + ("，欧美指欧洲、美国、加拿大" if regions else ""))
    p.add_argument("--search", help="片名关键词")
    for bound in ("min", "max"):
        for field, dtype in (("rating", float), ("year", int), ("votes", int)):
            p.add_argument(f"--{bound}-{field}", type=dtype)
    p.add_argument("--sort", choices=["rating", "rating_count", "year"], default="rating")
    p.add_argument("--asc", action="store_true")
    p.add_argument("-n", "--limit", type=int, default=10)
    p.add_argument("--pages", type=int, default=5, help="最多请求 1 到 5 页，每页 20 条")
    p.add_argument("--cursor", help="用上次的游标续查，须保持其他条件不变")
    p.add_argument("--exclude-id", type=tags, default=[])
    source = p.add_mutually_exclusive_group()
    source.add_argument("--input", type=Path, action="append", help="本地 Scout JSON，可重复")
    source.add_argument("--url-only", action="store_true", help="只生成链接，完全不联网")
    source.add_argument("--rank", help="改用 douban rank 的单类型榜单")
    history = p.add_mutually_exclusive_group()
    history.add_argument("--seen", type=Path, help="已看 JSON、CSV 或每行一个 ID 的文本文件")
    history.add_argument("--me", action="store_true", help="经用户要求，读取本机已配置的豆瓣看过")
    p.add_argument("--details", type=int, default=0, help="对前 0 到 10 部调用 douban movie")
    a = p.parse_args(argv)
    if not 1 <= a.pages <= 5 or not 1 <= a.limit <= 100 or not 0 <= a.details <= 10:
        p.error("pages 取 1–5，limit 取 1–100，details 取 0–10")
    for k, upper in (("rating", 10), ("votes", 10**12), ("year", 9999)):
        lo, hi = getattr(a, "min_" + k), getattr(a, "max_" + k)
        if not 0 <= (lo if lo is not None else 0) <= (hi if hi is not None else upper) <= upper:
            p.error(k + " 的取值或上下限不正确")
    if set(a.genres) & set(a.exclude_genres) or (a.any_genres and set(a.any_genres) <= set(a.exclude_genres)):
        p.error("类型条件冲突")
    if a.regions and set(a.regions) <= set(a.exclude_regions):
        p.error("地区条件冲突")
    if a.cursor and (a.input or a.rank):
        p.error("游标仅用于在线 Scout 查询")
    if a.rank and not re.fullmatch(r"[\u4e00-\u9fff]{1,12}", a.rank):
        p.error("排行榜只接受一个中文类型名")
    return a


def query_url(a, cursor=None):
    # Joining several matching regions can multiply genre counts in Scout's HAVING.
    regions = [] if a.genres and len(a.regions) > 1 else a.regions
    q = dict(type="movie", limit=20, sort_by=a.sort, sort_order="asc" if a.asc else "desc",
             min_year=a.min_year, max_year=a.max_year, min_rating=a.min_rating,
             max_rating=a.max_rating, min_rating_count=a.min_votes, search=a.search,
             genres=",".join(a.genres), exclude_genres=",".join(a.exclude_genres),
             regions=",".join(regions), cursor=cursor)
    return API + "?" + urlencode({k: v for k, v in q.items() if v is not None and v != ""})


def fetch(url, *, retry=True):
    req = Request(url, headers={"Accept": "application/json", "User-Agent": "douban-movie-filter/1.0"})
    try:
        with urlopen(req, timeout=15) as response:
            raw = response.read(2_000_001)
    except HTTPError as e:
        if e.code == 429:
            raise ValueError("瓣影寻踪限流，请稍后再查。") from e
        if retry and e.code in (502, 503, 504) and not (e.headers or {}).get("Retry-After"):
            e.close()
            time.sleep(2)
            return fetch(url, retry=False)
        raise ValueError(f"瓣影寻踪 HTTP {e.code}") from e
    except (URLError, TimeoutError, OSError, HTTPException) as e:
        raise ValueError("无法连接瓣影寻踪，可用 --url-only 生成链接后通过浏览器查阅。") from e
    if len(raw) > 2_000_000:
        raise ValueError("响应过大，已停止")
    data = json.loads(raw)
    if not isinstance(data, dict) or not isinstance(data.get("items"), list):
        raise ValueError("返回结构与瓣影寻踪接口不符")
    return data


def cli(*args):
    exe = shutil.which("douban.cmd") if sys.platform == "win32" else None
    exe = exe or shutil.which("douban")
    if not exe:
        raise ValueError("未找到 douban 命令，需要已安装的 @marvae24/douban-cli。")
    # Only constant verbs, validated numeric IDs, counts and Chinese genres reach the CLI.
    try:
        result = subprocess.run([exe, *args, "--json"], stdin=subprocess.DEVNULL,
                                capture_output=True, timeout=50, check=False)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise ValueError("douban 无法启动或查询超时") from e
    if result.returncode:
        raise ValueError(f"douban {args[0]} 查询失败，请检查命令版本、授权或限流情况。")
    return json.loads(result.stdout.decode("utf-8-sig")), bool(result.stderr.strip())


def movie_id(value):
    s = str(value).strip()
    match = re.fullmatch(r"(?:https?://movie\.douban\.com/subject/)?([1-9][0-9]{0,17})/?", s)
    if not match:
        raise ValueError("需要有效的豆瓣电影数字 ID 或条目链接")
    return match.group(1)


def seen_ids(a, warnings):
    ids = {movie_id(x) for x in a.exclude_id}
    if not (a.seen or a.me):
        return ids
    if a.me:
        data, warn = cli("me", "--limit", "300")
        warnings.append("只排除 douban me 当前默认用户可见的最近至多 300 条看过，可能不完整。")
        if warn:
            warnings.append("个人记录查询有警告，请检查可见范围。")
    else:
        raw = a.seen.read_text(encoding="utf-8-sig")
        if a.seen.suffix.lower() == ".csv":
            reader = csv.DictReader(io.StringIO(raw))
            if not set(reader.fieldnames or []) & {"id", "url"}:
                raise ValueError("已看 CSV 缺少 id 或 url 列")
            data = list(reader)
        elif a.seen.suffix.lower() == ".json":
            data = json.loads(raw)
        else:
            data = [s.strip() for s in raw.splitlines() if s.strip()]
    if isinstance(data, dict):
        meta = data.get("metadata", {})
        if meta.get("kind", "movie") != "movie":
            raise ValueError("需要电影观影记录")
        if meta.get("partial") or meta.get("warnings"):
            warnings.append("导出的看过记录可能不完整。")
        data = data.get("items")
    if not isinstance(data, list):
        raise ValueError("已看记录格式不支持")
    seen = set()
    for row in data:
        if isinstance(row, dict):
            if row.get("kind", "movie") != "movie" or row.get("status") in ("wish", "do", "想看", "在看"):
                continue
            if row.get("status") not in (None, "", "collect", "看过"):
                raise ValueError("无法识别观影状态")
            row = row.get("id") or row.get("url")
        seen.add(movie_id(row))
    if not seen:
        warnings.append("没有可用的看过记录，无法据此确认影片未看过。")
    return ids | seen


def normalize(r, ranked):
    if not isinstance(r, dict):
        raise ValueError("电影数据格式异常")
    if not ranked and r.get("type") == "tv":
        return None
    if not ranked and r.get("type") != "movie":
        raise ValueError("缺少电影类型标识")
    mid = movie_id(r.get("id"))
    year = str(r.get("release_date", ""))[:4] if ranked else r.get("year")
    year = int(year) if re.fullmatch("[0-9]{4}", str(year)) else None
    rating = r.get("rating")
    rating = float(rating) if rating not in (None, "", "-", "暂无评分") else None
    genres = r.get("types" if ranked else "genres", [])
    regions = r.get("regions", [])
    count = r.get("rating_count")
    if (not isinstance(r.get("title"), str) or not r["title"].strip()
            or rating is not None and not 0 <= rating <= 10
            or isinstance(r.get("rating"), bool) or type(count) is not int or count < 0
            or not all(isinstance(z, list) and all(isinstance(x, str) and x.strip() for x in z)
                       for z in (genres, regions))):
        raise ValueError("电影记录缺少有效的标题、评分人数或标签")
    return dict(id=mid, type="movie", title=r["title"], year=year, rating=rating,
                rating_count=count, genres=[g.strip() for g in genres], regions=[s.strip() for s in regions],
                url=f"https://movie.douban.com/subject/{mid}/", poster=f"{API}/{mid}/poster")


def accepts(a, m, *, defer_year=False):
    if a.search and a.search.casefold() not in m["title"].casefold():
        return False
    for key, option in (("year", "year"), ("rating", "rating"), ("rating_count", "votes")):
        if defer_year and key == "year":
            continue
        lo, hi = getattr(a, "min_" + option), getattr(a, "max_" + option)
        if lo is not None and (m[key] is None or m[key] < lo):
            return False
        if hi is not None and (m[key] is None or m[key] > hi):
            return False
    gs, rs = set(m["genres"]), set(m["regions"])
    return (set(a.genres) <= gs and (not a.any_genres or bool(gs.intersection(a.any_genres)))
            and not gs.intersection(a.exclude_genres) and (not a.exclude_genres or bool(gs))
            and (not a.regions or bool(rs.intersection(a.regions)))
            and not rs.intersection(a.exclude_regions) and (not a.exclude_regions or bool(rs)))


def pages(a, warnings):
    if a.input:
        for path in a.input:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
            if isinstance(data, list):
                data = {"items": data}
            if not isinstance(data, dict) or not isinstance(data.get("items"), list):
                raise ValueError("请输入 Scout JSON 对象或电影数组")
            yield data
    elif a.rank:
        items, warn = cli("rank", a.rank, "--limit", "100")
        if not isinstance(items, list):
            raise ValueError("榜单返回格式有误")
        if warn:
            warnings.append("排行榜命令返回警告，可能不完整。")
        warnings.append("仅覆盖指定类型高分榜。榜单上映日期可能为重映，未核实的年份仅供参考。")
        yield {"items": items}
    else:
        cursor = a.cursor
        used = set()
        for i in range(a.pages):
            if cursor in used:
                warnings.append("游标重复，已停止翻页。")
                return
            used.add(cursor)
            if i:
                time.sleep(1.2)
            try:
                data = fetch(query_url(a, cursor))
            except ValueError as exc:
                if not i:
                    raise
                warnings.append(f"后续页读取失败，结果不完整。{exc}")
                return
            yield data
            cursor = data.get("next_cursor")
            if not cursor:
                return
            if not isinstance(cursor, str):
                raise ValueError("接口游标格式异常")


def movie_detail(mid, warnings):
    d, warn = cli("movie", mid)
    if not isinstance(d, dict) or str(d.get("id")) != mid:
        raise ValueError("详情条目 ID 不匹配")
    if warn or d.get("warnings") or d.get("partial"):
        warnings.append(f"{mid} 详情可能不完整。")
    return {k: d[k] for k in ("directors", "actors", "durations", "summary", "languages",
                               "vendors", "rating", "year", "genres", "countries", "type") if k in d}


def confirm_rank_years(a, candidates, warnings):
    # The chart may give a local re-release date decades after the original film.
    verified = []
    for i, m in enumerate(candidates):
        if i == 10:
            warnings.append("已达榜单年份核验上限 10 部，其余未核验候选不计入结果。")
            break
        if i:
            time.sleep(1.2)
        try:
            detail = movie_detail(m["id"], warnings)
        except ValueError as exc:
            if not i:
                raise
            warnings.append(f"榜单年份核验中断，仅返回已核实的条目。{exc}")
            break
        if not re.fullmatch("[0-9]{4}", str(detail.get("year"))) or detail.get("type") != "movie":
            warnings.append(f'{m["id"]} 无法确认电影年份或类型，已跳过。')
            continue
        m["year"] = int(detail["year"])
        if accepts(a, m):
            if a.details:
                m["detail"] = detail
            verified.append(m)
    return verified


def run(a):
    if a.url_only:
        return {"query_url": query_url(a, a.cursor), "notice": "此链接仅包含服务端条件，须在本地按原条件复筛。"}
    warnings = []
    excluded = seen_ids(a, warnings)
    visited, matches = set(), []
    removed, scanned = 0, 0
    origin = "local" if a.input else "douban rank" if a.rank else "Douban Scout"
    check_years = bool(a.rank and (a.min_year is not None or a.max_year is not None or a.sort == "year"))
    for index, page in enumerate(pages(a, warnings), start=1):
        for row in page["items"]:
            m = normalize(row, bool(a.rank))
            if not m or m["id"] in visited:
                continue
            visited.add(m["id"])
            scanned += 1
            if check_years and a.min_year is not None and m["year"] and m["year"] < a.min_year:
                continue
            if accepts(a, m, defer_year=check_years):
                if m["id"] in excluded:
                    removed += 1
                else:
                    matches.append(m)
        if not a.input and len(matches) >= a.limit:
            break
    cursor = page.get("next_cursor")
    if cursor and len(matches) < a.limit:
        warnings.append("当前页数内未凑足指定数量，仍有后续候选。")
    def order(m):
        v = m[a.sort]
        sign = 1 if a.asc else -1
        return (v is None, sign * (v or 0), sign * int(m["id"]))
    matches.sort(key=order)
    if check_years:
        matches = confirm_rank_years(a, matches, warnings)
        matches.sort(key=order)
    items = matches[:a.limit]
    for m in items[a.details:]:
        m.pop("detail", None)
    for i, m in enumerate(items[:a.details]):
        if "detail" in m:
            continue
        if i:
            time.sleep(1.2)
        try:
            d = movie_detail(m["id"], warnings)
            m["detail"] = d
            if a.rank and re.fullmatch("[0-9]{4}", str(d.get("year"))):
                m["year"] = int(d["year"])
            if any(str(d[k]) != str(m[k]) for k in ("type", "year", "rating") if k in d):
                warnings.append(f'{m["id"]} 详情与候选数据有差异，请复核类型、年份和评分。')
        except ValueError as exc:
            warnings.append(f"详情补充中断，保留候选。{exc}")
            break
    return dict(source=origin, checked_at=datetime.now().astimezone().isoformat(timespec="seconds"),
                pages=index, scanned=scanned, excluded=removed, matched_in_scan=len(matches),
                returned=len(items), next_cursor=cursor, warnings=warnings, items=items)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        print(json.dumps(run(arguments()), ensure_ascii=False, indent=2))
    except (ValueError, OSError, TypeError, AttributeError) as error:
        print(json.dumps({"error": str(error)}, ensure_ascii=False))
        sys.exit(1)
