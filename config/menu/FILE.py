# -*- coding: utf-8 -*-
from app_types.app_gui_types import MenuItem

# 菜单名称
MENU_NAME = '文件'

# -------------------
# 菜单 action：key 为逻辑标识（QAction.setData 载体），label 为展示文案
# -------------------
CHANGE_WORK_DIR = MenuItem(key='change_work_dir', label='更换工作目录')
OPEN_WORK_DIR = MenuItem(key='open_work_dir', label='打开工作目录')
OUTPUT_STATIC_FILE = MenuItem(key='output_static_file', label='导出静态资源')
EXIT_APP = MenuItem(key='exit_app', label='退出')
