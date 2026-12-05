from PyQt5.QtCore import QTimer
from qfluentwidgets import (
    BodyLabel,
    MessageBoxBase,
    SwitchSettingCard,
    TextEdit,
)
from qfluentwidgets import FluentIcon as FIF
from qfluentwidgets.common.config import qconfig

from videocaptioner.ui.common.config import cfg
from videocaptioner.ui.components.SpinBoxSettingCard import SpinBoxSettingCard


class SubtitleSettingDialog(MessageBoxBase):
    """字幕设置对话框"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.titleLabel = BodyLabel(self.tr("字幕设置"), self)

        # 创建设置卡片
        self.split_card = SwitchSettingCard(
            FIF.ALIGNMENT,
            self.tr("字幕分割"),
            self.tr("字幕是否使用大语言模型进行智能断句"),
            cfg.need_split,
            self,
        )

        self.word_count_cjk_card = SpinBoxSettingCard(
            cfg.max_word_count_cjk,
            FIF.TILES,  # type: ignore
            self.tr("中文最大字数"),
            self.tr("单条字幕的最大字数 (对于中日韩等字符)"),
            minimum=8,
            maximum=50,
            parent=self,
        )

        self.word_count_english_card = SpinBoxSettingCard(
            cfg.max_word_count_english,
            FIF.TILES,  # type: ignore
            self.tr("英文最大单词数"),
            self.tr("单条字幕的最大单词数 (英文)"),
            minimum=8,
            maximum=50,
            parent=self,
        )

        # 增强上下文：全文字幕只读参考 + 术语表
        self.enhanced_context_card = SwitchSettingCard(
            FIF.DICTIONARY,
            self.tr("增强上下文"),
            self.tr(
                "将全文字幕作为只读参考并自动抽取术语表，提升跨段一致性与指代准确度；"
                "会增加每次请求的 token 消耗和翻译耗时"
            ),
            cfg.enhanced_context,
            self,
        )

        self.glossary_label = BodyLabel(
            self.tr("术语表（可选，仅增强上下文开启时生效；每行一条：原文=译文）"), self
        )
        self.glossary_edit = TextEdit(self)
        self.glossary_edit.setPlaceholderText(
            self.tr("例如：\n川口桜=川口樱\nMIDA=米达")
        )
        self.glossary_edit.setFixedHeight(90)
        self.glossary_edit.setText(cfg.glossary_text.value)

        # Debounce persistence so typing does not write settings on every key.
        self._glossary_timer = QTimer(self)
        self._glossary_timer.setSingleShot(True)
        self._glossary_timer.setInterval(500)
        self._glossary_timer.timeout.connect(self._save_glossary)
        self.glossary_edit.textChanged.connect(self._glossary_timer.start)

        # 添加到布局
        self.viewLayout.addWidget(self.titleLabel)
        self.viewLayout.addWidget(self.split_card)
        self.viewLayout.addWidget(self.word_count_cjk_card)
        self.viewLayout.addWidget(self.word_count_english_card)
        self.viewLayout.addWidget(self.enhanced_context_card)
        self.viewLayout.addWidget(self.glossary_label)
        self.viewLayout.addWidget(self.glossary_edit)
        # 设置间距
        self.viewLayout.setSpacing(10)

        # 设置窗口标题和宽度
        self.setWindowTitle(self.tr("字幕设置"))
        self.widget.setMinimumWidth(420)

        # 只显示取消按钮
        self.yesButton.hide()
        self.cancelButton.setText(self.tr("关闭"))

    def _save_glossary(self) -> None:
        """Persist the manual glossary after typing settles."""
        qconfig.set(cfg.glossary_text, self.glossary_edit.toPlainText())

    def reject(self) -> None:
        """Flush pending glossary edits before the dialog closes."""
        self._glossary_timer.stop()
        self._save_glossary()
        super().reject()
