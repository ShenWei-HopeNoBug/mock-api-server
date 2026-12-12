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
        Dialog.resize(520, 592)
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
        self.confirmPushButton = QPushButton(Dialog)
        self.confirmPushButton.setObjectName(u"confirmPushButton")
        self.confirmPushButton.setGeometry(QRect(430, 542, 71, 30))
        self.confirmPushButton.setFont(font)
        self.confirmPushButton.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))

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

        self.confirmPushButton.setText(QCoreApplication.translate("Dialog", u"\u786e\u5b9a", None))
    # retranslateUi

