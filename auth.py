"""
鉴权模块：登录/登出/密码验证
"""
import hashlib
from functools import wraps
from flask import session, redirect, url_for, request, render_template

from db import get_db


def hash_password(password):
    """密码哈希"""
    return hashlib.sha256(password.encode()).hexdigest()


def login_required(f):
    """登录保护装饰器：未登录的请求跳转到登录页"""
    @wraps(f)
    def decorated(*args, **kwargs):
        if 'user_id' not in session:
            return redirect(url_for('login'))
        return f(*args, **kwargs)
    return decorated


def current_user():
    """获取当前登录用户名"""
    return session.get('username', '')
