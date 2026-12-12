# -*- coding: utf-8 -*-
from app_types.app_gui_types import MenuItem

# 菜单名称
MENU_NAME = '帮助'

# -------------------
# 菜单 action：key 为逻辑标识（QAction.setData 载体），label 为展示文案
# -------------------
OPERATION_MANUAL = MenuItem(key='operation_manual', label='操作手册')
ABOUT = MenuItem(key='about', label='关于')
