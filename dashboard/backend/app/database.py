"""
数据库初始化与连接（SQLite）。

表：
- users          官网注册用户（含 is_admin 管理员、is_sub_admin 子管理员标记、最后访问时间）
- backtests      每个用户的回测任务与结果
- chart_drawings 每个用户在每只股票 K 线上画的线
- ai_usage       每个用户每天调用平台 AI 的次数
- stock_briefs   AI 研究员的每次分析（当时的数据、AI 解读、追问）
- ai_reviews     每次回测的 AI 评估（风险等级、过度拟合的可能）
- ai_chats       AI 问答的对话（每一轮的问题、回答和用到的数据）
- admin_audit    管理员做过的操作（改设置、停用用户、启动数据任务……；不记录密钥本身）
- ai_tokens      每天调用文本模型用掉的 token（服务商返回了用量时）
- point_lots / point_ledger  积分：每一批（有效期）和每一次增加、扣除
- redeem_codes / redeem_uses 兑换码和谁用过
- point_checkins 每日打卡（每人每天一行，含补签）
- point_makeup_cards 补签卡
- screen_briefs 条件选股的 AI 解读（同一组条件、同一天再看不重复扣次数）
- signup_emails 领过注册赠送积分的邮箱的“指纹”（注销账户时不删，同一个邮箱只送一次）
- paper_accounts 模拟账户（锁定的策略和设置、推进到哪一天、最近一次结果）
- user_milestones 每个用户第一次做成某件事的时间（目前是第一次跑出事件研究结果）
- feedback       用户反馈：建议、“有用吗”的评价、注销时匿名的离开原因

使用 Python 标准库 sqlite3，无需额外依赖。
数据库文件：backend/data/app.db
"""
import json
import os
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from .security import email_key, gen_salt, hash_password

_DB_DIR = os.path.abspath(os.getenv("FELLOWQUANT_DATA_DIR") or os.path.join(os.path.dirname(os.path.dirname(__file__)), "data"))
os.makedirs(_DB_DIR, exist_ok=True)
DB_PATH = os.path.join(_DB_DIR, "app.db")


def get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


# 模拟账户：创建时把策略规则、股票范围和风控复制一份锁住（package / universe / risk_limits 都是 JSON），
# 之后每次推进都按这份设置从 start_date 重新算到最新一天；result 是最近一次成功推进的结果。
PAPER_ACCOUNTS_TABLE = """
    CREATE TABLE IF NOT EXISTS paper_accounts (
        id             INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id        INTEGER NOT NULL,
        account_id     TEXT    NOT NULL UNIQUE,
        display_name   TEXT    NOT NULL,
        status         TEXT    NOT NULL DEFAULT 'WAITING',   -- WAITING / ACTIVE / FAILED
        package_id     TEXT    NOT NULL,
        package        TEXT    NOT NULL,
        market         TEXT    NOT NULL,
        universe       TEXT    NOT NULL,
        risk_limits    TEXT    NOT NULL,
        initial_cash   REAL    NOT NULL,
        start_date     TEXT    NOT NULL,
        last_date      TEXT,
        attempted_date TEXT,
        result         TEXT,
        error          TEXT,
        created_at     TEXT    NOT NULL,
        updated_at     TEXT    NOT NULL,
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
    )
"""


BACKTEST_JOBS_TABLE = """
CREATE TABLE IF NOT EXISTS backtest_jobs (
    id TEXT PRIMARY KEY, user_id INTEGER NOT NULL,
    payload TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'QUEUED',
    stage TEXT NOT NULL DEFAULT '等待计算名额', completed INTEGER NOT NULL DEFAULT 0,
    total INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL,
    started_at TEXT, finished_at TEXT, heartbeat_at TEXT, lease_at TEXT,
    result_id INTEGER, error TEXT,
    FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE,
    FOREIGN KEY(result_id) REFERENCES backtests(id) ON DELETE SET NULL
);
CREATE INDEX IF NOT EXISTS backtest_jobs_queue ON backtest_jobs(state, created_at);
CREATE TABLE IF NOT EXISTS factor_job_reports (
    job_id TEXT PRIMARY KEY,
    report TEXT NOT NULL,
    FOREIGN KEY(job_id) REFERENCES backtest_jobs(id) ON DELETE CASCADE
);
"""


def init_db() -> None:
    """建表与轻量迁移。可重复调用。"""
    with get_conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id            INTEGER PRIMARY KEY AUTOINCREMENT,
                name          TEXT    NOT NULL,
                email         TEXT    NOT NULL UNIQUE,
                password_hash TEXT    NOT NULL,
                salt          TEXT    NOT NULL,
                created_at    TEXT    NOT NULL,
                is_active     INTEGER NOT NULL DEFAULT 1,
                is_admin      INTEGER NOT NULL DEFAULT 0,
                avatar        TEXT    NOT NULL DEFAULT ''
            );
            CREATE TABLE IF NOT EXISTS backtests (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id    INTEGER NOT NULL,
                strategy   TEXT    NOT NULL,
                market     TEXT    NOT NULL,
                from_date  TEXT    NOT NULL,
                to_date    TEXT    NOT NULL,
                status     TEXT    NOT NULL DEFAULT '完成',
                result     TEXT,           -- JSON 文本：资金曲线与指标
                created_at TEXT    NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS strategy_packages (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id     INTEGER NOT NULL,
                package_id  TEXT    NOT NULL,
                name        TEXT    NOT NULL,
                definition  TEXT    NOT NULL,          -- JSON：RuleStrategyDefinition
                top_n       INTEGER NOT NULL,
                rebalance   TEXT    NOT NULL,
                source      TEXT    NOT NULL,
                created_at  TEXT    NOT NULL,
                UNIQUE(user_id, package_id),
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS custom_factors (
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id      INTEGER NOT NULL,
                name         TEXT    NOT NULL,
                display_name TEXT    NOT NULL DEFAULT '',
                description  TEXT    NOT NULL DEFAULT '',
                field        TEXT    NOT NULL,
                operator     TEXT    NOT NULL,
                window       INTEGER NOT NULL,
                window2      INTEGER,
                direction    INTEGER NOT NULL DEFAULT 1,
                expression   TEXT,
                created_at   TEXT    NOT NULL,
                UNIQUE(user_id, name),
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS risk_limits (
                user_id                  INTEGER PRIMARY KEY,
                enabled                  INTEGER NOT NULL DEFAULT 1,
                max_total_weight         REAL    NOT NULL DEFAULT 0.95,
                max_single_weight        REAL    NOT NULL DEFAULT 0.20,
                max_positions            INTEGER NOT NULL DEFAULT 20,
                minimum_cash_ratio       REAL    NOT NULL DEFAULT 0.05,
                max_drawdown             REAL    NOT NULL DEFAULT 0.25,
                daily_position_limits    INTEGER NOT NULL DEFAULT 1,
                drawdown_action          TEXT    NOT NULL DEFAULT 'reduce',
                drawdown_target_weight   REAL    NOT NULL DEFAULT 0.50,
                max_industry_weight      REAL    NOT NULL DEFAULT 1.0,
                updated_at               TEXT    NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS universe (
                user_id                 INTEGER PRIMARY KEY,
                symbols                 TEXT    NOT NULL DEFAULT '[]',   -- JSON 数组
                exclude_st              INTEGER NOT NULL DEFAULT 1,
                exclude_suspended       INTEGER NOT NULL DEFAULT 1,
                minimum_listing_days    INTEGER NOT NULL DEFAULT 60,
                minimum_history_days    INTEGER NOT NULL DEFAULT 120,
                minimum_average_amount  REAL    NOT NULL DEFAULT 0,
                updated_at              TEXT    NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS data_manifests (
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id      INTEGER NOT NULL,
                dataset      TEXT    NOT NULL,
                source       TEXT    NOT NULL,
                status       TEXT    NOT NULL,
                rows         INTEGER NOT NULL DEFAULT 0,
                message      TEXT    NOT NULL DEFAULT '',
                completed_at TEXT    NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS chart_drawings (
                user_id    INTEGER NOT NULL,
                symbol     TEXT    NOT NULL,                -- 6 位裸码
                drawings   TEXT    NOT NULL DEFAULT '[]',   -- JSON 数组
                updated_at TEXT    NOT NULL,
                PRIMARY KEY (user_id, symbol),
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS ai_usage (
                user_id INTEGER NOT NULL,
                day     TEXT    NOT NULL,                -- 北京时间日期
                kind    TEXT    NOT NULL,                -- brief / question / strategy
                count   INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (user_id, day, kind),
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS stock_briefs (
                id         TEXT    PRIMARY KEY,
                user_id    INTEGER NOT NULL,
                symbol     TEXT    NOT NULL,
                name       TEXT    NOT NULL,
                trade_date TEXT    NOT NULL,
                model      TEXT    NOT NULL DEFAULT '',     -- 空表示没有 AI 解读，只有数据
                facts      TEXT    NOT NULL,                -- JSON：当时的数据
                brief      TEXT,                            -- JSON：AI 解读
                questions  TEXT    NOT NULL DEFAULT '[]',   -- JSON：追问与回答
                created_at TEXT    NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS idx_stock_briefs_user ON stock_briefs(user_id, created_at);
            CREATE TABLE IF NOT EXISTS ai_chats (
                id         TEXT    PRIMARY KEY,
                user_id    INTEGER NOT NULL,
                title      TEXT    NOT NULL,                -- 第一个问题的开头
                turns      TEXT    NOT NULL DEFAULT '[]',   -- JSON：每一轮的问题、回答、用到的数据
                created_at TEXT    NOT NULL,
                updated_at TEXT    NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS idx_ai_chats_user ON ai_chats(user_id, updated_at);
            CREATE TABLE IF NOT EXISTS admin_audit (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                admin_id    INTEGER,
                admin_email TEXT    NOT NULL DEFAULT '',
                action      TEXT    NOT NULL,                -- settings.update / user.disable / data.start ...
                summary     TEXT    NOT NULL,                -- 给人看的一句话
                detail      TEXT    NOT NULL DEFAULT '{}',   -- JSON：改了哪些项、哪个用户……
                created_at  TEXT    NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_admin_audit_time ON admin_audit(created_at);
            CREATE TABLE IF NOT EXISTS ai_tokens (
                day        TEXT    PRIMARY KEY,               -- 北京时间日期
                calls      INTEGER NOT NULL DEFAULT 0,
                prompt     INTEGER NOT NULL DEFAULT 0,
                completion INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS ai_reviews (
                user_id     INTEGER NOT NULL,
                backtest_id INTEGER NOT NULL,
                review      TEXT    NOT NULL,                -- JSON：用到的数据和 AI 的估计
                created_at  TEXT    NOT NULL,
                PRIMARY KEY (user_id, backtest_id),
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            );
            -- 邀请码用过几次（.env 里的和管理后台生成的都记在这里）
            CREATE TABLE IF NOT EXISTS invite_uses (
                code TEXT PRIMARY KEY,
                used INTEGER NOT NULL DEFAULT 0
            );
            -- 管理员在管理后台生成的邀请码；停用以后不能再注册，用过的次数保留
            CREATE TABLE IF NOT EXISTS invite_codes (
                code       TEXT    PRIMARY KEY,
                max_uses   INTEGER,                         -- 空表示不限次数
                active     INTEGER NOT NULL DEFAULT 1,
                note       TEXT    NOT NULL DEFAULT '',
                created_at TEXT    NOT NULL
            );
            -- 每个用户的研究默认值（回测初始资金、持仓、调仓、区间，AI 研究员是否参考研究经验），JSON
            CREATE TABLE IF NOT EXISTS user_preferences (
                user_id    INTEGER PRIMARY KEY,
                data       TEXT    NOT NULL,
                updated_at TEXT    NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            );
            -- 每个用户第一次做成某件事的时间（第一次跑出事件研究结果 event_study、第一次条件选股 stock_screen）；
            -- 回测和 AI 研究员本来就有记录，不在这里重复。管理后台用它算“新用户多久跑出第一个结果”
            CREATE TABLE IF NOT EXISTS user_milestones (
                user_id INTEGER NOT NULL,
                kind    TEXT    NOT NULL,
                at      TEXT    NOT NULL,
                PRIMARY KEY (user_id, kind),
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            );
            -- 用户反馈：随时提的建议（suggestion）、第一次出结果后“有用吗”（useful，每人每个功能一条）、
            -- 注销时选的离开原因（leave，匿名，user_id 为空）。注销账户时这个人的建议和评价一起删除
            CREATE TABLE IF NOT EXISTS feedback (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                kind       TEXT    NOT NULL,
                user_id    INTEGER,
                view       TEXT    NOT NULL DEFAULT '',
                context    TEXT    NOT NULL DEFAULT '{}',
                rating     INTEGER,
                text       TEXT    NOT NULL DEFAULT '',
                contact_ok INTEGER NOT NULL DEFAULT 0,
                status     TEXT    NOT NULL DEFAULT 'new',
                admin_note TEXT    NOT NULL DEFAULT '',
                created_at TEXT    NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            );
            CREATE UNIQUE INDEX IF NOT EXISTS feedback_useful_once ON feedback(user_id, view) WHERE kind = 'useful';
            CREATE INDEX IF NOT EXISTS feedback_by_kind ON feedback(kind, status, created_at);
            -- 管理员在页面上改的平台设置，例如注册方式（registration = open / invite / closed）
            CREATE TABLE IF NOT EXISTS site_settings (
                key   TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            -- 全站每天用掉的 AI 次数（FELLOWQUANT_AI_DAILY_TOTAL）；不跟着用户删除，注销重注册不能重置
            CREATE TABLE IF NOT EXISTS ai_usage_total (
                day   TEXT PRIMARY KEY,
                count INTEGER NOT NULL DEFAULT 0
            );
            -- 积分：每一笔进账是一批（注册赠送、管理员发放、兑换码……），各有有效期；用的时候先用快过期的
            CREATE TABLE IF NOT EXISTS point_lots (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id    INTEGER NOT NULL,
                source     TEXT    NOT NULL,                -- signup / admin / redeem / purchase
                amount     INTEGER NOT NULL,
                remaining  INTEGER NOT NULL,
                expires_at TEXT    NOT NULL,                -- UTC
                created_at TEXT    NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS idx_point_lots_user ON point_lots(user_id, expires_at);
            -- 积分明细：每一次增加（正数）和扣除（负数）；调用失败退回时这一笔会删掉
            CREATE TABLE IF NOT EXISTS point_ledger (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id    INTEGER NOT NULL,
                delta      INTEGER NOT NULL,
                kind       TEXT    NOT NULL,                -- signup / admin / redeem / purchase / spend
                feature    TEXT    NOT NULL DEFAULT '',     -- 用在哪个功能（brief / chat ……）
                note       TEXT    NOT NULL DEFAULT '',
                detail     TEXT    NOT NULL DEFAULT '{}',   -- JSON：扣的时候从哪几批里扣了多少
                created_at TEXT    NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS idx_point_ledger_user ON point_ledger(user_id, id);
            -- 兑换码：每个码多少积分、兑换后多少天有效、能给几个账户用、多久以内能兑换
            -- 每日打卡：每人每天（北京时间）一行，主键保证一天只能打一次
            CREATE TABLE IF NOT EXISTS point_checkins (
                user_id    INTEGER NOT NULL,
                day        TEXT    NOT NULL,                -- 北京时间的日期 YYYY-MM-DD
                points     INTEGER NOT NULL,                -- 这天送了多少（补签的是 0）
                makeup     INTEGER NOT NULL DEFAULT 0,      -- 1：用补签卡补的
                created_at TEXT    NOT NULL,
                PRIMARY KEY (user_id, day),
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            );
            -- 条件选股的 AI 解读：同一个人、同一组条件和范围、同一个交易日只解读一次
            CREATE TABLE IF NOT EXISTS screen_briefs (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id    INTEGER NOT NULL,
                cache_key  TEXT    NOT NULL,
                trade_date TEXT    NOT NULL,
                result     TEXT    NOT NULL,                -- JSON：解读、引用的数据、模型
                created_at TEXT    NOT NULL,
                UNIQUE (user_id, cache_key),
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            );
            -- 补签卡：累计打卡送的，不过期；用掉以后记下补的是哪一天
            CREATE TABLE IF NOT EXISTS point_makeup_cards (
                id        INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id   INTEGER NOT NULL,
                earned_at TEXT    NOT NULL,
                used_day  TEXT,
                used_at   TEXT,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS idx_makeup_cards_user ON point_makeup_cards(user_id, used_day);
            CREATE TABLE IF NOT EXISTS redeem_codes (
                code       TEXT    PRIMARY KEY,
                points     INTEGER NOT NULL,
                valid_days INTEGER NOT NULL,
                max_uses   INTEGER,                         -- 空表示不限
                used       INTEGER NOT NULL DEFAULT 0,
                expires_at TEXT,                            -- 空表示一直能兑换
                active     INTEGER NOT NULL DEFAULT 1,
                note       TEXT    NOT NULL DEFAULT '',
                created_at TEXT    NOT NULL
            );
            -- 领过注册赠送积分的邮箱：只存“指纹”（security.email_key），看不出原来的邮箱；注销账户时不删
            CREATE TABLE IF NOT EXISTS signup_emails (
                email_key  TEXT    PRIMARY KEY,
                created_at TEXT    NOT NULL
            );
            -- 管理员加的昵称违禁词（内置的写在 app/quant/nicknames.py 里）；word_key 是统一写法后的，用来去重
            CREATE TABLE IF NOT EXISTS nickname_banned_words (
                word       TEXT    PRIMARY KEY,
                word_key   TEXT    NOT NULL UNIQUE,
                created_by TEXT    NOT NULL DEFAULT '',
                created_at TEXT    NOT NULL
            );
            CREATE TABLE IF NOT EXISTS redeem_uses (
                code    TEXT    NOT NULL,
                user_id INTEGER NOT NULL,
                used_at TEXT    NOT NULL,
                PRIMARY KEY (code, user_id),
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            );
            """
        )
        # 旧库迁移：补 is_admin 列（已存在则忽略）
        try:
            conn.execute("ALTER TABLE users ADD COLUMN is_admin INTEGER NOT NULL DEFAULT 0")
        except sqlite3.OperationalError:
            pass
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(users)")}
        if "token_version" not in columns:
            conn.execute("ALTER TABLE users ADD COLUMN token_version INTEGER NOT NULL DEFAULT 0")
        if "last_seen_at" not in columns:
            conn.execute("ALTER TABLE users ADD COLUMN last_seen_at TEXT")
        # 子管理员：能进管理后台管普通用户，但没有管理员的系统权限和使用特权（见 routes/admin.py）。
        if "is_sub_admin" not in columns:
            conn.execute("ALTER TABLE users ADD COLUMN is_sub_admin INTEGER NOT NULL DEFAULT 0")
        if "avatar" not in columns:
            conn.execute("ALTER TABLE users ADD COLUMN avatar TEXT NOT NULL DEFAULT ''")
        if "makeup" not in {row["name"] for row in conn.execute("PRAGMA table_info(point_checkins)")}:
            conn.execute("ALTER TABLE point_checkins ADD COLUMN makeup INTEGER NOT NULL DEFAULT 0")
        # 以前建过一张没有任何代码写入的模拟账户表：空的直接换成现在的结构，万一有数据就改名留着。
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(paper_accounts)")}
        if columns and "package" not in columns:
            if conn.execute("SELECT COUNT(*) FROM paper_accounts").fetchone()[0]:
                conn.execute("ALTER TABLE paper_accounts RENAME TO paper_accounts_legacy")
            else:
                conn.execute("DROP TABLE paper_accounts")
        conn.execute(PAPER_ACCOUNTS_TABLE)
        # 这张表以前没有：已经领过注册积分的账户补记一下，注销后再用同一个邮箱注册就不再送。
        gifted = conn.execute(
            "SELECT u.email, MIN(l.created_at) AS created_at FROM users u JOIN point_ledger l ON l.user_id = u.id AND l.kind = 'signup' GROUP BY u.id"
        ).fetchall()
        conn.executemany("INSERT OR IGNORE INTO signup_emails (email_key, created_at) VALUES (?, ?)",
                         [(email_key(row["email"]), row["created_at"]) for row in gifted])

    with get_conn() as conn:
        conn.executescript(BACKTEST_JOBS_TABLE)
        if "lease_at" not in {row[1] for row in conn.execute("PRAGMA table_info(backtest_jobs)")}:
            conn.execute("ALTER TABLE backtest_jobs ADD COLUMN lease_at TEXT")
        if "archived_at" not in {row[1] for row in conn.execute("PRAGMA table_info(backtests)")}:
            conn.execute("ALTER TABLE backtests ADD COLUMN archived_at TEXT")
        if "expression" not in {row[1] for row in conn.execute("PRAGMA table_info(custom_factors)")}:
            conn.execute("ALTER TABLE custom_factors ADD COLUMN expression TEXT")
        if "preset" not in {row[1] for row in conn.execute("PRAGMA table_info(universe)")}:
            conn.execute("ALTER TABLE universe ADD COLUMN preset TEXT")
        if "max_industry_weight" not in {row[1] for row in conn.execute("PRAGMA table_info(risk_limits)")}:
            conn.execute("ALTER TABLE risk_limits ADD COLUMN max_industry_weight REAL NOT NULL DEFAULT 1.0")
        _migrate_output_dirs(conn)

    # No public default credentials. Bootstrap only when explicitly configured.
    email = os.getenv("FELLOWQUANT_ADMIN_EMAIL", "").strip().lower()
    password = os.getenv("FELLOWQUANT_ADMIN_PASSWORD", "")
    if email and password:
        if len(password) < 12:
            raise ValueError("管理员初始密码至少需要 12 位")
        with get_conn() as conn:
            row = conn.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone()
            if not row:
                salt = gen_salt()
                conn.execute(
                    "INSERT INTO users (name, email, password_hash, salt, created_at, is_admin) VALUES (?,?,?,?,?,?)",
                    ("管理员", email, hash_password(password, salt), salt, _now(), 1),
                )


def _migrate_output_dirs(conn: sqlite3.Connection) -> None:
    """将历史记录中能对应到当前 runtime/runs 的绝对 output_dir 迁为相对路径 runs/<id>。"""

    runs_root = Path(DB_PATH).resolve().parent / "runtime" / "runs"
    if not runs_root.is_dir():
        return
    safe_id = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
    for table in ("backtests", "paper_accounts"):
        rows = conn.execute(
            f"SELECT id, result FROM {table} WHERE result IS NOT NULL AND result LIKE '%output_dir%'"
        ).fetchall()
        for row in rows:
            try:
                payload = json.loads(row["result"])
            except (TypeError, ValueError):
                continue
            if not isinstance(payload, dict):
                continue
            raw = payload.get("output_dir")
            if not isinstance(raw, str) or raw.startswith("runs/"):
                continue
            parts = [segment for segment in re.split(r"[\\/]+", raw.strip()) if segment]
            if len(parts) < 2 or parts[-2] != "runs":
                continue
            run_id = parts[-1]
            if run_id in {".", ".."} or not safe_id.fullmatch(run_id):
                continue
            if (runs_root / run_id).is_dir():
                payload["output_dir"] = f"runs/{run_id}"
                conn.execute(
                    f"UPDATE {table} SET result = ? WHERE id = ?",
                    (json.dumps(payload, ensure_ascii=False), row["id"]),
                )


# 应用启动时确保表与种子存在
init_db()
