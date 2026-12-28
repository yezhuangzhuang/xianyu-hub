"""闲鱼协议层基础工具（mid/uuid/device_id/sign/cookie 解析）。"""
import hashlib
import random
import time
from typing import Dict


def trans_cookies(cookies_str: str) -> Dict[str, str]:
    """cookies 字符串 -> 字典"""
    if not cookies_str:
        raise ValueError("cookies不能为空")
    cookies_str = str(cookies_str).replace("\ufeff", "").strip()
    cookies = {}
    for cookie in cookies_str.split(";"):
        cookie = cookie.strip()
        if "=" in cookie:
            key, value = cookie.split("=", 1)
            cookies[key.strip()] = value.strip()
    return cookies


def cookie_dict_to_str(d: Dict[str, str]) -> str:
    return "; ".join(f"{k}={v}" for k, v in d.items())


def generate_mid() -> str:
    return f"{int(1000 * random.random())}{int(time.time() * 1000)} 0"


def generate_uuid() -> str:
    return f"-{int(time.time() * 1000)}1"


def generate_device_id(user_id: str) -> str:
    """对 unb 生成 36 位设备 ID（与社区实现一致）"""
    chars = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
    result = []
    for i in range(36):
        if i in (8, 13, 18, 23):
            result.append("-")
        elif i == 14:
            result.append("4")
        elif i == 19:
            rand_val = int(16 * random.random())
            result.append(chars[(rand_val & 0x3) | 0x8])
        else:
            result.append(chars[int(16 * random.random())])
    return "".join(result) + "-" + user_id


def generate_sign(t: str, token: str, data: str, app_key: str = "34839810") -> str:
    msg = f"{token}&{t}&{app_key}&{data}"
    return hashlib.md5(msg.encode("utf-8")).hexdigest()
