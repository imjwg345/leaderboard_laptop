# leaderboard_laptop.py
# 노트북 전용 랭킹 대시보드 (Firestore 읽기)
# - 오늘 TOP10
# - 최근 10게임 로그
# - 전체 통계(총플레이/총승리/평균 시도(승리))
# - 난이도별 랭킹 탭(쉬움/보통/어려움)
# - 명예의 전당(최고기록 1등 고정 카드)

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import streamlit as st
import firebase_admin
from firebase_admin import credentials, firestore

# -----------------------------
# Firestore 설정
# -----------------------------
COL_PLAYERS = "updown_players"       # 플레이어 요약
COL_LOGS = "updown_game_logs"        # 게임 1판 로그(오늘/최근/난이도별에 사용)

KST = ZoneInfo("Asia/Seoul")


@st.cache_resource
def get_db():
    """
    ✅ 추천(배포/공유): Streamlit secrets에 service account dict 넣기
      st.secrets["FIREBASE_SERVICE_ACCOUNT"] = { ...json 내용... }

    ✅ 로컬 실행: st.secrets 대신, 아래처럼 경로를 쓰고 싶으면
      st.secrets["FIREBASE_CRED_PATH"] = "C:/.../serviceAccountKey.json"
    """
    if not firebase_admin._apps:
        if "FIREBASE_SERVICE_ACCOUNT" in st.secrets:
            cred = credentials.Certificate(dict(st.secrets["FIREBASE_SERVICE_ACCOUNT"]))
            firebase_admin.initialize_app(cred)
        elif "FIREBASE_CRED_PATH" in st.secrets:
            cred = credentials.Certificate(st.secrets["FIREBASE_CRED_PATH"])
            firebase_admin.initialize_app(cred)
        else:
            raise RuntimeError(
                "Firestore 접속 정보가 없습니다.\n"
                "st.secrets에 FIREBASE_SERVICE_ACCOUNT(dict) 또는 FIREBASE_CRED_PATH(str)를 넣어주세요."
            )
    return firestore.client()


def kst_now() -> datetime:
    return datetime.now(tz=KST)


def kst_day_range(dt: datetime):
    start = dt.replace(hour=0, minute=0, second=0, microsecond=0)
    end = start + timedelta(days=1)
    return start, end


def safe_float(x, default=None):
    try:
        return float(x)
    except Exception:
        return default


def safe_int(x, default=0):
    try:
        return int(x)
    except Exception:
        return default


# -----------------------------
# 읽기 함수들
# -----------------------------
def fetch_players_summary(db):
    # updown_players: {plays, wins, best_attempts, best_time_sec, last_play}
    rows = []
    for doc in db.collection(COL_PLAYERS).stream():
        d = doc.to_dict() or {}
        if d.get("best_attempts") is None:
            # 승리 기록이 없어도 통계엔 포함될 수 있으니, rows에 넣어도 되지만
            # 랭킹 표시엔 제외될 수 있게 best_attempts None 처리
            pass
        rows.append(
            {
                "name": doc.id,
                "plays": safe_int(d.get("plays", 0), 0),
                "wins": safe_int(d.get("wins", 0), 0),
                "best_attempts": d.get("best_attempts"),
                "best_time_sec": d.get("best_time_sec"),
                "last_play": d.get("last_play", ""),
            }
        )
    return rows


def fetch_recent_logs(db, limit=10):
    # 로그 스키마 예시:
    # {name, result("win"/"loss"), attempts, time_sec, difficulty, ts (Firestore Timestamp)}
    q = db.collection(COL_LOGS).order_by("ts", direction=firestore.Query.DESCENDING).limit(limit)
    rows = []
    for doc in q.stream():
        d = doc.to_dict() or {}
        ts = d.get("ts")
        ts_kst_str = ""
        if ts is not None:
            try:
                dt = ts.to_datetime().astimezone(KST)
                ts_kst_str = dt.strftime("%Y-%m-%d %H:%M:%S")
            except Exception:
                ts_kst_str = str(ts)

        rows.append(
            {
                "time(KST)": ts_kst_str,
                "nickname": d.get("name", ""),
                "result": d.get("result", ""),
                "attempts": d.get("attempts", ""),
                "time_sec": d.get("time_sec", ""),
                "difficulty": d.get("difficulty", ""),
            }
        )
    return rows


def fetch_today_top10(db):
    now = kst_now()
    start, end = kst_day_range(now)

    # 오늘 로그 중 win만 가져와서 "플레이어별 오늘 최고"를 파이썬에서 계산
    q = (
        db.collection(COL_LOGS)
        .where("ts", ">=", start)
        .where("ts", "<", end)
        .where("result", "==", "win")
    )

    best_by_player = {}  # name -> (attempts, time_sec)
    for doc in q.stream():
        d = doc.to_dict() or {}
        name = d.get("name")
        if not name:
            continue
        attempts = safe_int(d.get("attempts"), None)
        tsec = safe_float(d.get("time_sec"), None)
        if attempts is None:
            continue
        if tsec is None:
            tsec = 10**9

        cur = best_by_player.get(name)
        cand = (attempts, tsec)
        if cur is None or cand < cur:
            best_by_player[name] = cand

    rows = []
    for name, (a, t) in best_by_player.items():
        rows.append({"nickname": name, "best_attempts": a, "best_time_sec": t})

    rows.sort(key=lambda x: (x["best_attempts"], x["best_time_sec"]))
    return rows[:10]


def fetch_difficulty_top(db, difficulty: str, limit=10):
    # 난이도별: logs에서 win만 필터 -> 플레이어별 베스트 -> 정렬
    q = (
        db.collection(COL_LOGS)
        .where("difficulty", "==", difficulty)
        .where("result", "==", "win")
    )

    best_by_player = {}
    for doc in q.stream():
        d = doc.to_dict() or {}
        name = d.get("name")
        if not name:
            continue
        attempts = safe_int(d.get("attempts"), None)
        tsec = safe_float(d.get("time_sec"), None)
        if attempts is None:
            continue
        if tsec is None:
            tsec = 10**9
        cand = (attempts, tsec)
        cur = best_by_player.get(name)
        if cur is None or cand < cur:
            best_by_player[name] = cand

    rows = []
    for name, (a, t) in best_by_player.items():
        rows.append({"nickname": name, "best_attempts": a, "best_time_sec": t})

    rows.sort(key=lambda x: (x["best_attempts"], x["best_time_sec"]))
    return rows[:limit]


def hall_of_fame_from_players(players):
    # updown_players 기준 최강 1등(전체 최고 기록)
    best = None  # (attempts, time_sec, name)
    for p in players:
        a = p.get("best_attempts")
        if a is None:
            continue
        t = p.get("best_time_sec")
        t = safe_float(t, 10**9)
        cand = (int(a), t, p["name"])
        if best is None or cand < best:
            best = cand
    return best


def compute_stats(players, recent_logs):
    total_plays = sum(p.get("plays", 0) for p in players)
    total_wins = sum(p.get("wins", 0) for p in players)

    # 평균 정답 시도(승리한 게임만): logs에서 win의 attempts 평균
    win_attempts = []
    for r in recent_logs:
        if str(r.get("result", "")).lower() == "win":
            try:
                win_attempts.append(int(r.get("attempts")))
            except Exception:
                pass
    avg_win_attempts = (sum(win_attempts) / len(win_attempts)) if win_attempts else None
    return total_plays, total_wins, avg_win_attempts


# -----------------------------
# UI
# -----------------------------
st.set_page_config(page_title="The Random — Leaderboard (Laptop)", page_icon="🏆", layout="wide")
st.title("🏆 The Random (Remastered) — 랭킹 대시보드 (노트북용)")

db = get_db()

# 데이터 로드
players = fetch_players_summary(db)
recent10 = fetch_recent_logs(db, limit=10)
today_top10 = fetch_today_top10(db)
hof = hall_of_fame_from_players(players)

total_plays, total_wins, avg_win_attempts = compute_stats(players, recent10)

# 명예의 전당 카드
st.subheader("👑 명예의 전당")
if hof is None:
    st.info("아직 최고 기록(승리 기록)이 없습니다.")
else:
    a, t, name = hof
    st.metric("1등(전체 최고기록)", f"{name}", help="전체 최고 기록 1등")
    c1, c2 = st.columns(2)
    with c1:
        st.metric("최고 시도 횟수", f"{a}회")
    with c2:
        st.metric("최고 시간", "-" if t >= 10**9 else f"{t:.2f}s")

st.divider()

# 통계
st.subheader("📊 전체 통계")
c1, c2, c3 = st.columns(3)
with c1:
    st.metric("총 플레이 수(plays 합)", total_plays)
with c2:
    st.metric("총 승리 수(wins 합)", total_wins)
with c3:
    st.metric("평균 정답 시도(최근 로그 기준)", "-" if avg_win_attempts is None else f"{avg_win_attempts:.2f}회")

st.divider()

# 오늘 TOP10
st.subheader("📅 오늘 TOP 10 (오늘 날짜 기준)")
if not today_top10:
    st.info("오늘 승리 로그가 아직 없습니다. (updown_game_logs에 오늘 기록이 쌓이면 자동 표시됩니다.)")
else:
    st.dataframe(today_top10, use_container_width=True, hide_index=True)

st.divider()

# 난이도별 탭
st.subheader("🎚️ 난이도별 랭킹")
tab_easy, tab_norm, tab_hard = st.tabs(["쉬움", "보통", "어려움"])
with tab_easy:
    rows = fetch_difficulty_top(db, "쉬움", limit=10)
    st.dataframe(rows if rows else [{"안내": "쉬움 승리 로그가 없습니다."}], use_container_width=True, hide_index=True)
with tab_norm:
    rows = fetch_difficulty_top(db, "보통", limit=10)
    st.dataframe(rows if rows else [{"안내": "보통 승리 로그가 없습니다."}], use_container_width=True, hide_index=True)
with tab_hard:
    rows = fetch_difficulty_top(db, "어려움", limit=10)
    st.dataframe(rows if rows else [{"안내": "어려움 승리 로그가 없습니다."}], use_container_width=True, hide_index=True)

st.divider()

# 최근 10게임 로그
st.subheader("🧾 최근 10게임 로그")
if not recent10:
    st.info("아직 로그가 없습니다. (게임 앱이 updown_game_logs에 기록을 남기도록 하면 표시됩니다.)")
else:
    st.dataframe(recent10, use_container_width=True, hide_index=True)

st.caption("※ 이 페이지는 Firestore에서 읽기만 합니다. (쓰기/삭제 없음)")
