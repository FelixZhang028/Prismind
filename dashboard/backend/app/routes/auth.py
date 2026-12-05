"""
认证 REST 接口，挂载在 /api/v1/auth 下。

- GET  /registration      现在能不能注册、要不要邀请码、要不要邮箱验证码
- POST /register/code     注册前发验证码到要注册的邮箱
- POST /register          官网注册 → 写入 SQLite users 表（要邮箱验证码，可能还要邀请码）
- POST /login             登录校验 → 返回签名令牌
- POST /logout            退出登录：这个账户在所有设备上的令牌一起作废
- POST /password          修改密码（要旧密码）；其他设备上的登录随之作废
- POST /name              修改自己的昵称（每天最多 5 次，不能有违禁词）
- POST /avatar            修改自己的预设头像（每天最多 20 次）
- POST /delete            注销账户：删除这个账户和它的全部数据（可以附一个匿名的离开原因）
- POST /forgot/request    忘记密码：填注册邮箱 → 发送验证码到邮箱
- POST /forgot/reset      忘记密码：校验验证码 → 重置密码
- GET  /me                凭令牌获取当前用户信息（功能台鉴权守卫调用）

管理员停用的账户不能登录，已经登录的也会立即失效。

注册要先验证邮箱（填发到邮箱的验证码），防止随便编一个邮箱就注册、领注册积分。邮件服务没有配置时：
开放注册暂时不能注册（页面会说明），凭邀请码注册照常（邀请码由管理员控制）。
``FELLOWQUANT_SIGNUP_EMAIL_CODE=off`` 关闭邮箱验证（只用于自己电脑上试用和测试）。

登录、注册、找回密码都限制频率（见 ``app.quant.rate_limit``）。
"""
import hmac
import os
import re
import secrets
import time
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from pydantic import BaseModel, Field

from ..database import get_conn
from ..quant import avatars, feedback, mailer, nicknames, points, rate_limit, registration
from ..security import (
    create_token,
    decode_token,
    gen_salt,
    hash_password,
    needs_rehash,
    verify_password,
)

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])

_EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")

# 忘记密码验证码（内存存储）：{user_id: (code, expires_at, attempts)}
_RESET_CODES: dict[int, tuple[str, float, int]] = {}
# 注册验证码（内存存储）：{邮箱（小写）: (code, expires_at, attempts)}
_SIGNUP_CODES: dict[str, tuple[str, float, int]] = {}
RESET_CODE_TTL = 10 * 60          # 验证码有效期：10 分钟
RESET_CODE_MAX_ATTEMPTS = 5       # 验证码最多可尝试次数
# 密码的长度：太长的密码会让每次加密都很慢，可以被用来拖慢服务器。
PASSWORD_MIN, PASSWORD_MAX = 8, 128

# 频率限制：(次数, 秒数)
LOGIN_PER_IP = (30, 15 * 60)                 # 同一地址 15 分钟最多尝试 30 次登录
LOGIN_FAILURES_PER_EMAIL_IP = (5, 15 * 60)   # 同一地址对同一账户 15 分钟内输错 5 次就暂停
LOGIN_FAILURES_PER_EMAIL = (50, 15 * 60)     # 多地址撞库保护：同一账户 15 分钟内累计输错 50 次暂停
REGISTER_PER_IP = (5, 60 * 60)        # 同一地址每小时最多注册 5 个账户
FORGOT_PER_IP = (10, 60 * 60)
FORGOT_PER_EMAIL = (3, 60 * 60)
RENAME_PER_USER = (5, 24 * 60 * 60)   # 每个账户一天最多改 5 次昵称
AVATAR_PER_USER = (20, 24 * 60 * 60)  # 每个账户一天最多换 20 次头像
SIGNUP_CODE_PER_IP = (10, 60 * 60)    # 同一地址每小时最多发 10 次注册验证码
SIGNUP_CODE_PER_EMAIL = (3, 60 * 60)  # 同一邮箱每小时最多 3 次（也防止拿网站去轰炸别人的邮箱）
NO_MAIL_MESSAGE = "网站还没有配置邮件服务，暂时不能注册，请稍后再来或联系管理员。"
# 最后访问时间最多每 5 分钟写一次，不必每个请求都写数据库。
SEEN_EVERY = timedelta(minutes=5)
DISABLED_MESSAGE = "这个账户已被停用，如有疑问请联系管理员。"


class RegisterIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=200, description="昵称（整理空格后最多 40 个字）")
    email: str = Field(..., max_length=254, description="邮箱")
    password: str = Field(..., min_length=PASSWORD_MIN, max_length=PASSWORD_MAX, description="密码 8 到 128 位")
    invite_code: str = Field("", max_length=64, description="邀请码（需要时）")
    email_code: str = Field("", max_length=8, description="发到邮箱的验证码（需要时）")


class SignupCodeIn(BaseModel):
    email: str = Field(..., max_length=254, description="要注册的邮箱")


class LoginIn(BaseModel):
    email: str = Field(..., max_length=254, description="邮箱")
    password: str = Field(..., max_length=PASSWORD_MAX, description="密码")


class PasswordIn(BaseModel):
    old_password: str = Field(..., max_length=PASSWORD_MAX)
    new_password: str = Field(..., min_length=PASSWORD_MIN, max_length=PASSWORD_MAX)


class NameIn(BaseModel):
    name: str = Field(..., max_length=200, description="新昵称（整理空格后最多 40 个字）")


class AvatarIn(BaseModel):
    avatar: str = Field("", max_length=40, description="预设头像标识（样式:配色），留空恢复默认")


class DeleteIn(BaseModel):
    password: str = Field(..., max_length=PASSWORD_MAX)
    # 选填的离开原因：匿名保存，账户删了以后还能统计（见 quant/feedback.py）
    reason: str = Field("", max_length=20)
    reason_text: str = Field("", max_length=300)


class UserOut(BaseModel):
    id: int
    name: str
    email: str
    avatar: str = ""
    created_at: str
    is_admin: bool = False
    is_sub_admin: bool = False


def _user_to_out(row) -> dict:
    return {
        "id": row["id"],
        "name": row["name"],
        "email": row["email"],
        "avatar": str(row["avatar"] or "") if "avatar" in row.keys() else "",
        "created_at": row["created_at"],
        "is_admin": bool(row["is_admin"]) if "is_admin" in row.keys() else False,
        "is_sub_admin": bool(row["is_sub_admin"]) if "is_sub_admin" in row.keys() else False,
    }


def get_current_user(authorization: str | None = Header(default=None)) -> dict:
    """依赖项：从 Authorization: Bearer <token> 解析当前用户。"""
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="未登录或令牌缺失")
    token = authorization.split(" ", 1)[1].strip()
    payload = decode_token(token)
    if not payload:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="令牌无效或已过期")
    with get_conn() as conn:
        row = conn.execute(
            "SELECT id, name, email, avatar, created_at, is_admin, is_sub_admin, is_active, token_version, last_seen_at FROM users WHERE id = ?", (payload["uid"],)
        ).fetchone()
    if not row:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="用户不存在")
    if not row["is_active"]:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=DISABLED_MESSAGE)
    if payload.get("ver", 0) != row["token_version"]:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="登录已失效，请重新登录")
    _mark_seen(row["id"], row["last_seen_at"])
    return _user_to_out(row)


def _mark_seen(user_id: int, last_seen: str | None) -> None:
    """记下用户最后一次访问的时间（管理后台的“今天活跃”用）。"""

    now = datetime.now(timezone.utc)
    try:
        if last_seen and now - datetime.fromisoformat(last_seen) < SEEN_EVERY:
            return
    except ValueError:
        pass
    with get_conn() as conn:
        conn.execute("UPDATE users SET last_seen_at = ? WHERE id = ?", (now.isoformat(), user_id))


def _password_row(user_id: int):
    with get_conn() as conn:
        return conn.execute(
            "SELECT id, name, email, password_hash, salt, created_at, is_admin, token_version FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()


def email_code_required() -> bool:
    """注册要不要验证邮箱（``FELLOWQUANT_SIGNUP_EMAIL_CODE=off`` 时不要）；邮件服务没有配置时见 :func:`signup_status`。"""

    if os.getenv("FELLOWQUANT_SIGNUP_EMAIL_CODE", "on").strip().lower() in ("0", "off", "false", "no"):
        return False
    return True


def signup_status() -> dict:
    """注册方式，要不要邮箱验证码，现在能不能注册（不能时说明原因）。"""

    mode, need_code = registration.mode(), email_code_required()
    reason = ""
    if mode == "closed":
        reason = "暂时不开放注册。"
    elif need_code and not mailer.configured() and mode == "open":
        reason = NO_MAIL_MESSAGE
    # 凭邀请码注册时，没有邮件服务也照常注册（邀请码由管理员控制）。
    return {"mode": mode, "email_code": need_code and mailer.configured(), "available": not reason, "reason": reason}


@router.get("/registration", summary="现在能不能注册、要不要邀请码和邮箱验证码")
def registration_mode():
    return signup_status()


@router.post("/register/code", summary="注册前发验证码到要注册的邮箱")
def signup_code(body: SignupCodeIn, request: Request):
    email = body.email.strip().lower()
    status_now = signup_status()
    if not status_now["available"]:
        raise HTTPException(status_code=403 if status_now["mode"] == "closed" else 503, detail=status_now["reason"])
    if not status_now["email_code"]:
        raise HTTPException(status_code=400, detail="现在注册不需要邮箱验证码")
    if not _EMAIL_RE.match(email):
        raise HTTPException(status_code=400, detail="邮箱格式不正确")
    previous = _SIGNUP_CODES.get(email)
    if previous and previous[1] - RESET_CODE_TTL > time.time() - 60:         # 一分钟内再点：不算次数
        raise HTTPException(status_code=429, detail="请等待一分钟后重新获取验证码")
    rate_limit.check(f"signup-code-ip:{rate_limit.client_ip(request)}", *SIGNUP_CODE_PER_IP, "获取验证码太频繁")
    rate_limit.check(f"signup-code-email:{email}", *SIGNUP_CODE_PER_EMAIL, "这个邮箱获取验证码太频繁")
    with get_conn() as conn:
        if conn.execute("SELECT 1 FROM users WHERE email = ?", (email,)).fetchone():
            raise HTTPException(status_code=409, detail="该邮箱已被注册，可以直接登录或找回密码")
    code = f"{secrets.randbelow(1000000):06d}"
    try:
        mailer.send_mail(email, "【镜思】注册验证码",
                         f"您的注册验证码是 {code}，10 分钟内有效。若非本人操作，请忽略此邮件，不会有账户被创建。")
    except Exception:
        raise HTTPException(status_code=503, detail="验证码邮件发送失败，请检查邮箱地址或稍后重试") from None
    _SIGNUP_CODES[email] = (code, time.time() + RESET_CODE_TTL, 0)
    return {"message": f"验证码已发到 {email}，10 分钟内有效。没收到的话看看垃圾邮件。", "expires_in": RESET_CODE_TTL}


def _check_signup_code(email: str, given: str) -> None:
    """注册时核对邮箱验证码；对了就作废，错了记一次，错 5 次要重新获取。"""

    entry = _SIGNUP_CODES.get(email)
    if not entry:
        raise HTTPException(status_code=400, detail="请先获取邮箱验证码")
    code, expires_at, attempts = entry
    if time.time() > expires_at:
        _SIGNUP_CODES.pop(email, None)
        raise HTTPException(status_code=400, detail="验证码已过期，请重新获取")
    if attempts >= RESET_CODE_MAX_ATTEMPTS:
        _SIGNUP_CODES.pop(email, None)
        raise HTTPException(status_code=400, detail="验证码错误次数过多，请重新获取")
    if not hmac.compare_digest(code, given.strip()):
        _SIGNUP_CODES[email] = (code, expires_at, attempts + 1)
        raise HTTPException(status_code=400, detail="验证码错误")
    _SIGNUP_CODES.pop(email, None)


@router.post("/register", response_model=UserOut, status_code=status.HTTP_201_CREATED)
def register(body: RegisterIn, request: Request):
    try:
        name = nicknames.check(body.name)
    except nicknames.NicknameError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    email = body.email.strip().lower()
    if not _EMAIL_RE.match(email):
        raise HTTPException(status_code=400, detail="邮箱格式不正确")
    status_now = signup_status()
    if not status_now["available"]:
        raise HTTPException(status_code=403 if status_now["mode"] == "closed" else 503, detail=status_now["reason"])
    rate_limit.check(f"register:{rate_limit.client_ip(request)}", *REGISTER_PER_IP, "注册太频繁")
    if status_now["email_code"]:
        _check_signup_code(email, body.email_code)
    salt = gen_salt()
    pwd_hash = hash_password(body.password, salt)
    now = datetime.now(timezone.utc).isoformat()
    try:
        with get_conn() as conn:
            conn.execute("BEGIN IMMEDIATE")
            # 邀请码和账户在同一个事务里：注册失败（例如邮箱已注册）不会用掉邀请码。
            registration.claim(conn, body.invite_code)
            cur = conn.execute(
                "INSERT INTO users (name, email, password_hash, salt, created_at) VALUES (?,?,?,?,?)",
                (name, email, pwd_hash, salt, now),
            )
            uid = cur.lastrowid
            points.ensure_signup(conn, uid)               # 注册赠送的积分，和账户一起生效
            row = conn.execute(
                "SELECT id, name, email, avatar, created_at, is_admin FROM users WHERE id = ?", (uid,)
            ).fetchone()
    except HTTPException:
        raise
    except Exception as e:  # 唯一约束冲突
        if "UNIQUE" in str(e).upper():
            raise HTTPException(status_code=409, detail="该邮箱已被注册")
        raise
    return _user_to_out(row)


@router.post("/login")
def login(body: LoginIn, request: Request):
    email = body.email.strip().lower()
    ip = rate_limit.client_ip(request)
    rate_limit.check(f"login-ip:{ip}", *LOGIN_PER_IP, "登录尝试太频繁")
    # 失败次数按“邮箱 + 来源地址”计，防止他人输错 5 次锁死本人；另设宽松的按邮箱总上限防多地址撞库。
    ip_failures = f"login-fail:{email}:{ip}"
    email_failures = f"login-fail-email:{email}"
    rate_limit.check(ip_failures, *LOGIN_FAILURES_PER_EMAIL_IP, "这个账户密码输错次数太多", record=False)
    rate_limit.check(email_failures, *LOGIN_FAILURES_PER_EMAIL, "这个账户密码输错次数太多", record=False)
    with get_conn() as conn:
        row = conn.execute(
            "SELECT id, name, email, avatar, password_hash, salt, created_at, is_admin, is_sub_admin, is_active, token_version FROM users WHERE email = ?",
            (email,),
        ).fetchone()
    if not row or not verify_password(body.password, row["salt"], row["password_hash"]):
        rate_limit.record(ip_failures, LOGIN_FAILURES_PER_EMAIL_IP[1])
        rate_limit.record(email_failures, LOGIN_FAILURES_PER_EMAIL[1])
        raise HTTPException(status_code=401, detail="邮箱或密码错误")
    rate_limit.clear(ip_failures)
    if not row["is_active"]:
        # 密码对了才说明停用，猜密码的人看不出这个账户的状态。
        raise HTTPException(status_code=403, detail=DISABLED_MESSAGE)
    if needs_rehash(row["password_hash"]):
        # 以前的密码哈希强度低：登录成功时用现在的强度重新加密（这时才知道密码）。
        salt = gen_salt()
        with get_conn() as conn:
            conn.execute("UPDATE users SET password_hash = ?, salt = ? WHERE id = ?",
                         (hash_password(body.password, salt), salt, row["id"]))
    token = create_token(row["id"], row["name"], row["token_version"])
    return {"token": token, "user": _user_to_out(row)}


@router.post("/logout", summary="退出登录：这个账户所有设备上的登录一起作废")
def logout(current: dict = Depends(get_current_user)):
    with get_conn() as conn:
        conn.execute("UPDATE users SET token_version = token_version + 1 WHERE id = ?", (current["id"],))
    return {"message": "已退出登录"}


@router.post("/password", summary="修改密码")
def change_password(body: PasswordIn, current: dict = Depends(get_current_user)):
    rate_limit.check(f"password:{current['id']}", 10, 60 * 60, "修改密码太频繁")
    row = _password_row(current["id"])
    if not verify_password(body.old_password, row["salt"], row["password_hash"]):
        raise HTTPException(status_code=400, detail="原密码不正确")
    salt = gen_salt()
    with get_conn() as conn:
        conn.execute(
            "UPDATE users SET password_hash = ?, salt = ?, token_version = token_version + 1 WHERE id = ?",
            (hash_password(body.new_password, salt), salt, current["id"]),
        )
    # 其他设备上的登录都已作废；这台设备换一个新令牌，不用重新登录。
    return {"message": "密码已修改，其他设备需要重新登录", "token": create_token(row["id"], row["name"], row["token_version"] + 1)}


@router.post("/name", response_model=UserOut, summary="修改自己的昵称")
def change_name(body: NameIn, current: dict = Depends(get_current_user)):
    # 管理员可以用“官方”这类词；普通用户不行，免得冒充平台。
    try:
        name = nicknames.check(body.name, allow_banned=current["is_admin"])
    except nicknames.NicknameError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    if name == current["name"]:
        return current
    if not current["is_admin"]:
        rate_limit.check(f"rename:{current['id']}", *RENAME_PER_USER, "今天改昵称的次数用完了")
    with get_conn() as conn:
        conn.execute("UPDATE users SET name = ? WHERE id = ?", (name, current["id"]))
    return {**current, "name": name}


@router.post("/avatar", response_model=UserOut, summary="修改自己的头像")
def change_avatar(body: AvatarIn, current: dict = Depends(get_current_user)):
    """设置预设头像或恢复默认；无效标识拒绝保存。"""
    try:
        avatar = avatars.normalize(body.avatar)
    except avatars.AvatarError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    if avatar == current.get("avatar", ""):
        return current
    if not current["is_admin"]:
        rate_limit.check(f"avatar:{current['id']}", *AVATAR_PER_USER, "今天更换头像的次数用完了")
    with get_conn() as conn:
        conn.execute("UPDATE users SET avatar = ? WHERE id = ?", (avatar, current["id"]))
    return {**current, "avatar": avatar}


@router.post("/delete", summary="注销账户：删除这个账户和它的全部数据")
def delete_account(body: DeleteIn, current: dict = Depends(get_current_user)):
    from ..quant.accounts import delete_account as remove

    if current["is_admin"]:
        raise HTTPException(status_code=403, detail="管理员账户不能在这里注销。")
    rate_limit.check(f"delete:{current['id']}", 10, 60 * 60, "操作太频繁")
    row = _password_row(current["id"])
    if not verify_password(body.password, row["salt"], row["password_hash"]):
        raise HTTPException(status_code=400, detail="密码不正确")
    try:
        feedback.record_leave(body.reason, body.reason_text)
    except feedback.FeedbackError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    remove(current["id"])
    return {"message": "账户和全部数据已删除"}


# 找回密码只看邮箱：昵称可以改（管理员也能改），用户不一定记得现在的昵称。验证码只发到注册邮箱，
# 不知道邮箱密码的人拿不到。``name`` 留着是为了兼容旧页面，不再使用。
class ForgotRequestIn(BaseModel):
    name: str = Field("", max_length=200, description="不再使用")
    email: str = Field(..., max_length=254, description="邮箱")


class ForgotResetIn(BaseModel):
    name: str = Field("", max_length=200, description="不再使用")
    email: str = Field(..., max_length=254, description="邮箱")
    code: str = Field(..., min_length=4, max_length=8, description="验证码")
    new_password: str = Field(..., min_length=PASSWORD_MIN, max_length=PASSWORD_MAX, description="新密码 8 到 128 位")


def _find_user_by_email(email: str):
    """按邮箱查找可以登录的用户（不区分大小写）。"""
    with get_conn() as conn:
        return conn.execute(
            "SELECT id, name, email FROM users WHERE email = ? AND is_active = 1", (email.strip().lower(),)
        ).fetchone()


@router.post("/forgot/request")
def forgot_request(body: ForgotRequestIn, request: Request):
    """Send reset codes to the registered mailbox; never expose codes in API responses."""
    if not mailer.configured():
        raise HTTPException(status_code=503, detail="密码重置邮件服务尚未配置，请联系管理员")
    if not _EMAIL_RE.match(body.email.strip()):
        raise HTTPException(status_code=400, detail="邮箱格式不正确")
    rate_limit.check(f"forgot-ip:{rate_limit.client_ip(request)}", *FORGOT_PER_IP, "获取验证码太频繁")
    rate_limit.check(f"forgot-email:{body.email.strip().lower()}", *FORGOT_PER_EMAIL, "获取验证码太频繁")
    row = _find_user_by_email(body.email)
    message = {"message": "如果这个邮箱注册过，验证码会发到这个邮箱", "expires_in": RESET_CODE_TTL}
    if not row:
        return message
    previous = _RESET_CODES.get(row["id"])
    if previous and previous[1] - RESET_CODE_TTL > time.time() - 60:
        raise HTTPException(status_code=429, detail="请等待一分钟后重新获取验证码")
    code = f"{secrets.randbelow(1000000):06d}"
    try:
        mailer.send_mail(row["email"], "【镜思】密码重置验证码", f"您的验证码是 {code}，10 分钟内有效。若非本人操作，请忽略此邮件。")
    except Exception:
        raise HTTPException(status_code=503, detail="验证码邮件发送失败，请稍后重试") from None
    _RESET_CODES[row["id"]] = (code, time.time() + RESET_CODE_TTL, 0)
    return message



@router.post("/forgot/reset")
def forgot_reset(body: ForgotResetIn, request: Request):
    """忘记密码第二步：校验验证码并重置密码。"""
    rate_limit.check(f"forgot-ip:{rate_limit.client_ip(request)}", *FORGOT_PER_IP, "尝试太频繁")
    row = _find_user_by_email(body.email)
    if not row:
        raise HTTPException(status_code=400, detail="请先获取验证码")
    entry = _RESET_CODES.get(row["id"])
    if not entry:
        raise HTTPException(status_code=400, detail="请先获取验证码")
    code, expires_at, attempts = entry
    if time.time() > expires_at:
        _RESET_CODES.pop(row["id"], None)
        raise HTTPException(status_code=400, detail="验证码已过期，请重新获取")
    if attempts >= RESET_CODE_MAX_ATTEMPTS:
        _RESET_CODES.pop(row["id"], None)
        raise HTTPException(status_code=400, detail="验证码错误次数过多，请重新获取")
    if not hmac.compare_digest(code, body.code.strip()):
        _RESET_CODES[row["id"]] = (code, expires_at, attempts + 1)
        raise HTTPException(status_code=400, detail="验证码错误")
    # 验证通过：清除验证码并用新盐更新密码
    _RESET_CODES.pop(row["id"], None)
    salt = gen_salt()
    with get_conn() as conn:
        conn.execute(
            "UPDATE users SET password_hash = ?, salt = ?, token_version = token_version + 1 WHERE id = ?",
            (hash_password(body.new_password, salt), salt, row["id"]),
        )
    return {"message": "密码重置成功，请使用新密码登录"}


@router.get("/me", response_model=UserOut, dependencies=[Depends(get_current_user)])
def me(current: dict = Depends(get_current_user)):
    return current
