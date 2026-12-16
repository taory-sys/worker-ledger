"""
WSGI 入口文件 - PythonAnywhere 用这个启动 Flask 应用
"""
import os
import sys

# 把项目目录加入 Python 路径
project_dir = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, project_dir)

# 设置环境变量
os.environ['SECRET_KEY'] = os.environ.get('SECRET_KEY', 'workerledger2026secretkey')
os.environ['INIT_USERNAME'] = 'admin'
os.environ['INIT_PASSWORD'] = os.environ.get('INIT_PASSWORD', 'admin123')

from app import app, init_db, create_default_user

# 启动时初始化数据库和用户
init_db()
create_default_user(username='admin', password=os.environ.get('INIT_PASSWORD', 'admin123'))

application = app
