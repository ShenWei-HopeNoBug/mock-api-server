# -*- coding: utf-8 -*-
from app_types.app_gui_types import MenuItem

# 菜单名称
MENU_NAME = '编辑'

# -------------------
# 菜单 action：key 为逻辑标识（QAction.setData 载体），label 为展示文案
# -------------------
MITMPROXY_EDIT = MenuItem(key='mitmproxy_edit', label='编辑抓包配置')
DOWNLOAD_EDIT = MenuItem(key='download_edit', label='编辑下载配置')
SERVER_EDIT = MenuItem(key='server_edit', label='编辑服务配置')
MITMPROXY_DATA_EDIT = MenuItem(key='mitmproxy_data_edit', label='编辑Mock数据')
DOWNLOAD_PROXY_EDIT = MenuItem(key='download_proxy_edit', label='编辑下载代理配置')
