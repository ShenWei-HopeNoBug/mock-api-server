# -*- coding: utf-8 -*-

################################################################################
## Form generated from reading UI file 'win_ui.ui'
##
## Created by: Qt User Interface Compiler version 6.10.3
##
## WARNING! All changes made in this file will be lost when recompiling UI file!
################################################################################

from PySide6.QtCore import (QCoreApplication, QDate, QDateTime, QLocale,
    QMetaObject, QObject, QPoint, QRect,
    QSize, QTime, QUrl, Qt)
from PySide6.QtGui import (QBrush, QColor, QConicalGradient, QCursor,
    QFont, QFontDatabase, QGradient, QIcon,
    QImage, QKeySequence, QLinearGradient, QPainter,
    QPalette, QPixmap, QRadialGradient, QTransform)
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog,
    QLabel, QLayout, QPushButton, QSizePolicy,
    QSpinBox, QVBoxLayout, QWidget)

class Ui_Dialog(object):
    def setupUi(self, Dialog):
        if not Dialog.objectName():
            Dialog.setObjectName(u"Dialog")
        Dialog.resize(520, 624)
        self.verticalLayoutWidget = QWidget(Dialog)
        self.verticalLayoutWidget.setObjectName(u"verticalLayoutWidget")
        self.verticalLayoutWidget.setGeometry(QRect(20, 20, 481, 381))
        self.verticalLayout = QVBoxLayout(self.verticalLayoutWidget)
        self.verticalLayout.setSpacing(0)
        self.verticalLayout.setObjectName(u"verticalLayout")
        self.verticalLayout.setSizeConstraint(QLayout.SetMaximumSize)
        self.verticalLayout.setContentsMargins(0, 0, 0, 0)
        self.incrementalSaveCheckBox = QCheckBox(Dialog)
        self.incrementalSaveCheckBox.setObjectName(u"incrementalSaveCheckBox")
        self.incrementalSaveCheckBox.setGeometry(QRect(20, 412, 220, 32))
        font = QFont()
        font.setPointSize(10)
        self.incrementalSaveCheckBox.setFont(font)
        self.incrementalSaveCheckBox.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.flushBatchSizeLabel = QLabel(Dialog)
        self.flushBatchSizeLabel.setObjectName(u"flushBatchSizeLabel")
        self.flushBatchSizeLabel.setGeometry(QRect(250, 412, 70, 32))
        self.flushBatchSizeLabel.setFont(font)
        self.flushBatchSizeLabel.setAlignment(Qt.AlignVCenter)
        self.flushBatchSizeSpinBox = QSpinBox(Dialog)
        self.flushBatchSizeSpinBox.setObjectName(u"flushBatchSizeSpinBox")
        self.flushBatchSizeSpinBox.setGeometry(QRect(325, 412, 80, 32))
        self.flushBatchSizeSpinBox.setFont(font)
        self.flushBatchSizeSpinBox.setMinimum(1)
        self.flushBatchSizeSpinBox.setMaximum(2000)
        self.managedBrowserCheckBox = QCheckBox(Dialog)
        self.managedBrowserCheckBox.setObjectName(u"managedBrowserCheckBox")
        self.managedBrowserCheckBox.setGeometry(QRect(20, 452, 300, 32))
        self.managedBrowserCheckBox.setFont(font)
        self.managedBrowserCheckBox.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.resetManagedBrowserButton = QPushButton(Dialog)
        self.resetManagedBrowserButton.setObjectName(u"resetManagedBrowserButton")
        self.resetManagedBrowserButton.setGeometry(QRect(330, 452, 170, 30))
        self.resetManagedBrowserButton.setFont(font)
        self.resetManagedBrowserButton.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.managedBrowserKindLabel = QLabel(Dialog)
        self.managedBrowserKindLabel.setObjectName(u"managedBrowserKindLabel")
        self.managedBrowserKindLabel.setGeometry(QRect(20, 492, 80, 32))
        self.managedBrowserKindLabel.setFont(font)
        self.managedBrowserKindLabel.setAlignment(Qt.AlignVCenter)
        self.managedBrowserKindComboBox = QComboBox(Dialog)
        self.managedBrowserKindComboBox.addItem("")
        self.managedBrowserKindComboBox.addItem("")
        self.managedBrowserKindComboBox.addItem("")
        self.managedBrowserKindComboBox.setObjectName(u"managedBrowserKindComboBox")
        self.managedBrowserKindComboBox.setGeometry(QRect(105, 492, 200, 30))
        self.managedBrowserKindComboBox.setFont(font)
        self.managedBrowserKindComboBox.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.captureRecordCheckBox = QCheckBox(Dialog)
        self.captureRecordCheckBox.setObjectName(u"captureRecordCheckBox")
        self.captureRecordCheckBox.setGeometry(QRect(20, 532, 140, 32))
        self.captureRecordCheckBox.setFont(font)
        self.captureRecordCheckBox.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.captureWatchCheckBox = QCheckBox(Dialog)
        self.captureWatchCheckBox.setObjectName(u"captureWatchCheckBox")
        self.captureWatchCheckBox.setGeometry(QRect(170, 532, 170, 32))
        self.captureWatchCheckBox.setFont(font)
        self.captureWatchCheckBox.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.agentDispatchCheckBox = QCheckBox(Dialog)
        self.agentDispatchCheckBox.setObjectName(u"agentDispatchCheckBox")
        self.agentDispatchCheckBox.setGeometry(QRect(350, 532, 160, 32))
        self.agentDispatchCheckBox.setFont(font)
        self.agentDispatchCheckBox.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.confirmPushButton = QPushButton(Dialog)
        self.confirmPushButton.setObjectName(u"confirmPushButton")
        self.confirmPushButton.setGeometry(QRect(430, 574, 71, 30))
        self.confirmPushButton.setFont(font)
        self.confirmPushButton.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.captureConfigPushButton = QPushButton(Dialog)
        self.captureConfigPushButton.setObjectName(u"captureConfigPushButton")
        self.captureConfigPushButton.setGeometry(QRect(250, 574, 170, 30))
        self.captureConfigPushButton.setFont(font)
        self.captureConfigPushButton.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))

        self.retranslateUi(Dialog)

        QMetaObject.connectSlotsByName(Dialog)
    # setupUi

    def retranslateUi(self, Dialog):
        Dialog.setWindowTitle(QCoreApplication.translate("Dialog", u"Dialog", None))
        self.incrementalSaveCheckBox.setText(QCoreApplication.translate("Dialog", u"\u8fb9\u6293\u8fb9\u5b58\uff08\u5d29\u6e83\u53ea\u4e22\u6700\u540e\u4e00\u6279\uff09", None))
        self.flushBatchSizeLabel.setText(QCoreApplication.translate("Dialog", u"\u6512\u6279\u9608\u503c\uff1a", None))
        self.managedBrowserCheckBox.setText(QCoreApplication.translate("Dialog", u"\u542f\u52a8\u6293\u5305\u65f6\u81ea\u52a8\u6253\u5f00\u6258\u7ba1\u6d4f\u89c8\u5668", None))
        self.resetManagedBrowserButton.setText(QCoreApplication.translate("Dialog", u"\u91cd\u7f6e\u6258\u7ba1\u6d4f\u89c8\u5668\u6570\u636e", None))
        self.managedBrowserKindLabel.setText(QCoreApplication.translate("Dialog", u"\u6258\u7ba1\u6d4f\u89c8\u5668\uff1a", None))
        self.managedBrowserKindComboBox.setItemText(0, QCoreApplication.translate("Dialog", u"\u81ea\u52a8\u68c0\u6d4b\uff08Chrome \u4f18\u5148\uff09", None))
        self.managedBrowserKindComboBox.setItemText(1, QCoreApplication.translate("Dialog", u"\u4ec5 Chrome", None))
        self.managedBrowserKindComboBox.setItemText(2, QCoreApplication.translate("Dialog", u"\u4ec5 Edge", None))

#if QT_CONFIG(tooltip)
        self.captureRecordCheckBox.setToolTip(QCoreApplication.translate("Dialog", u"\u5f55\u5236\u63a5\u53e3\u6570\u636e\u4e0e\u9759\u6001\u8d44\u6e90\u5165\u5e93\uff1b\u5173\u95ed\u540e\u4e0b\u65b9\u6293\u5305\u8303\u56f4\u4e0e\u8fb9\u6293\u8fb9\u5b58\u4e0d\u751f\u6548", None))
#endif // QT_CONFIG(tooltip)
        self.captureRecordCheckBox.setText(QCoreApplication.translate("Dialog", u"\u5f55\u5236\u63a5\u53e3\u6570\u636e", None))
#if QT_CONFIG(tooltip)
        self.captureWatchCheckBox.setToolTip(QCoreApplication.translate("Dialog", u"\u547d\u4e2d capture.db \u5df2\u542f\u7528\u89c4\u5219\u7684\u8bf7\u6c42\u4ea7\u751f\u76d1\u63a7\u4e8b\u4ef6\uff08\u89c4\u5219\u7ecf\u5e93\u7ba1\u7406\uff0c\u7f16\u8f91\u9762\u4e3a\u540e\u7eed\u8fed\u4ee3\uff09", None))
#endif // QT_CONFIG(tooltip)
        self.captureWatchCheckBox.setText(QCoreApplication.translate("Dialog", u"\u76d1\u63a7\u89c4\u5219\u89e6\u53d1", None))
#if QT_CONFIG(tooltip)
        self.agentDispatchCheckBox.setToolTip(QCoreApplication.translate("Dialog", u"\u76d1\u63a7\u4e8b\u4ef6\u6295\u9012\u5230 agent sink\uff08\u987b\u76d1\u63a7\u89c4\u5219\u89e6\u53d1\u5f00\u3001\u89c4\u5219\u7ed1\u5b9a\u53ef\u7528 sink\uff1b\u6bcf\u6761\u6295\u9012\u4e3a\u4e00\u6b21 agent \u56de\u5408\uff09", None))
#endif // QT_CONFIG(tooltip)
        self.agentDispatchCheckBox.setText(QCoreApplication.translate("Dialog", u"\u6295\u9012\u5230 agent", None))
        self.confirmPushButton.setText(QCoreApplication.translate("Dialog", u"\u786e\u5b9a", None))
#if QT_CONFIG(tooltip)
        self.captureConfigPushButton.setToolTip(QCoreApplication.translate("Dialog", u"\u4e8b\u4ef6\u7c7b\u578b / \u89e6\u53d1\u89c4\u5219 / \u6295\u9012 sink \u7684\u53ef\u89c6\u5316\u7ba1\u7406\uff08capture.db\uff09", None))
#endif // QT_CONFIG(tooltip)
        self.captureConfigPushButton.setText(QCoreApplication.translate("Dialog", u"\u76d1\u63a7\u4e0e\u6295\u9012\u914d\u7f6e\u2026", None))
    # retranslateUi

