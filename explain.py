"""Volatile evidence for the control-center preview only. No raw context or IDs."""

from dataclasses import dataclass, field


@dataclass
class Trace:
    sources: dict = field(default_factory=dict)
    initial: tuple = ()
    status: str = ""
    count: int = 0

    def mark(self, words, label):
        for word in words:
            self.sources.setdefault(word, set()).add(label)

    def rows(self, words, page, demo=False):
        start = page * 6
        for pos, word in enumerate(words[start : start + 6], start + 1):
            if demo:
                yield word, "—", "固定示例"
                continue
            if word in self.initial:
                old = self.initial.index(word) + 1
                movement = str(pos) if old == pos else f"{old} → {pos}"
                labels = " · ".join(sorted(self.sources.get(word, ()))) or "未标注"
            else:
                movement = f"新增 → {pos}"
                labels = " · ".join(
                    ["扩展拼音候选", *sorted(self.sources.get(word, ()))]
                )
            yield word, movement, labels

    def summary(self, words, tails, page, demo):
        if demo:
            source = "固定示例，输入拼音查看实际来源"
        elif page:
            return "翻页中 · 返回第一页可查看续写"
        elif self.status == "选词后再续写":
            return "自适应 · 选词后再续写"
        elif not tails:
            return "暂无续写" if words else "输入拼音，查看候选来自哪些词库"
        elif len(tails) == 1 and words:
            return "仅首选词 · 暂无后续建议"
        else:
            source = {
                "本机言泉模型 · 实时预测": "言泉短续写",
                "本人表达偏好": "表达风格",
                "角色口癖 · 文档补全": "文档口癖",
                "对白角色 · 本地 Qwen": "对白模拟 · 本地 Qwen",
            }.get(self.status, "本地续写")
        if not tails:
            return source
        n = self.count or len(tails)
        return f"Tab  {n - len(tails) + 1} / {n}    ·    {source}"
