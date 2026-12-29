# -*- coding: utf-8 -*-
from config.theme import qss
from qt_ui.common_style import CHECK_BOX, COMBO_BOX, DIALOG_BASE, LINE_EDIT, SPIN_BOX, button_group

window = (
  DIALOG_BASE + button_group(
    '#confirmPushButton', '#resetManagedBrowserButton',
    '#devinPathPickButton', '#devinPathClearButton')
  + SPIN_BOX + CHECK_BOX + COMBO_BOX + LINE_EDIT
  + qss('''
  #dispatchHintLabel{
    color:$DISABLED_TEXT;
    font-size:9pt;
  }
''')
)
