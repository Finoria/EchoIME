"""Small, offline technical vocabulary prior for Solo. No user data or training."""

import re

# A cue activates a topic only in the current clause. Avoid broad cues such as
# 项目, 文件 and 安装 on their own, which are common outside software.
TOPICS = (
    (
        "编程 源码 源代码 代码 函数 程序员 编译 变量 参数 编程语言 语法 脚本 接口 模块 指针 类名 编译器 编程课",
        "变量 函数 参数 返回值 返回 类型 接口 方法 代码 注释 数组 循环 递归 内存 异常 调试 编译 运行 测试 数据 语法 括号 对象 逻辑 整数 常量 字符串 指针 模块 定义 声明 初始化 调用 报错 源码 日志 命名 空格 缩进 实现 优化 错误 输出 输入 泄漏 泄露 地址 线程 队列 枚举",
    ),
    (
        "服务器 数据库 客户端 浏览器 网页 网站 网络连接 路由器 防火墙 域名 带宽 端口 连接超时",
        "服务器 服务 数据库 连接 访问 请求 响应 超时 重试 端口 域名 缓存 清理 刷新 网络 地址 协议 证书 备份 恢复 查询 数据 记录 日志 索引 搜索 密码 权限 登录 验证 失败 配置 弹窗 页面 下载 上传 文件 安全 中断 断开",
    ),
    (
        "安装包 软件包 项目依赖 构建工具 运行环境 开发环境 仓库 版本库 代码库 分支合并 依赖包",
        "环境 版本 依赖 插件 配置 路径 更新 安装 卸载 分支 提交 合并 冲突 推送 拉取 源码 仓库 模块 权限 下载 构建 发布 回滚 部署 脚本 文件 目录",
    ),
    (
        "输入法 快捷键 操作系统 鼠标 键盘 界面 工具栏 菜单栏 对话框 文件夹 文本框 桌面图标 剪贴板",
        "输入法 选项 菜单 窗口 弹窗 快捷键 桌面 图标 按钮 开关 文本 文件 文件夹 路径 目录 复制 粘贴 剪贴板 保存 输入 设置 输出 候选 拼音 删除 撤销 光标 排序 选中 预览 字体 显示 隐藏",
    ),
)
GROUPS = tuple(
    (tuple(cues.split()), frozenset(words.split())) for cues, words in TOPICS
)
BREAK = re.compile(r"[。！？!?；;，,\r\n]")


# Match complete tool names in mixed Chinese/English clauses. Restrict the
# extra vocabulary to the tool's domain, not all technical topics at once.
TOOLS = (
    ("python java javascript typescript rust golang kotlin", GROUPS[0][1]),
    ("sql mysql postgresql sqlite redis http https tcp nginx", GROUPS[1][1]),
    ("git github gitlab npm pip cmake", GROUPS[2][1]),
    ("docker kubernetes", GROUPS[2][1] | {"日志", "端口", "容器"}),
)
TOOL_WORDS = {name: words for names, words in TOOLS for name in names.split()}
TOOL_WINDOW = max(map(len, TOOL_WORDS)) + 6
TOKEN = re.compile(r"(?<![a-zA-Z0-9_])[a-zA-Z0-9_]+")
TOPIC_SHIFT = re.compile(
    r"[。！？!?；;，,、.\r\n]|课|老师|讲师|讲座|考试|教材|作者|团队|同事|朋友|同学|工程师|开发者|用户|社区|培训|之后|以后|之前|但是|不过"
)


def vocabulary(before, *, tools=False, contextual=True):
    clause = BREAK.split(before[-32:])[-1]
    active = set()
    compound = any(x in clause for x in ("项目", "软件", "程序", "插件")) and any(
        x in clause for x in ("安装", "升级", "部署", "卸载", "更新", "构建")
    )
    if compound:
        active.update(GROUPS[2][1])
    for cues, words in GROUPS:
        if any(cue in clause for cue in cues):
            active.update(words)
    result = {w: 3.0 if compound and w in GROUPS[2][1] else 1.5 for w in active}
    if tools:
        # Search before truncating so a long identifier cannot become a cue.
        for match in TOKEN.finditer(before, max(0, len(before) - TOOL_WINDOW)):
            if len(before) - match.end() > 6 or TOPIC_SHIFT.search(before, match.end()):
                continue
            # A bare possessive does not distinguish tool usage from a
            # personal account of learning about the tool.
            if before[match.end() :].strip() == "的":
                continue
            for word in TOOL_WORDS.get(match[0].lower(), ()):
                result[word] = max(result.get(word, 0), 2.5)
    if tools and contextual:
        # Require a nearby technical topic before using a short phrase cue.
        tail = clause[-16:]
        if "整数" in result:
            if re.search(
                r"(?:随机|有符号|无符号|转换为|转成|转为|一个正|一个负|加上一个)$", tail
            ):
                result["整数"] += 2.0
            elif re.search(
                r"(?:加上|补充|添加|加|写|改成)(?:一行|一段|中文|英文)?$", tail
            ):
                result["注释"] += 1.4
        if "响应" in result and re.search(
            r"(?:查看|检查|解析|等待|读取|接收).{0,9}(?:请求|服务|服务器|返回)的?$",
            tail,
        ):
            result["响应"] += 1.8
    return result


def reserve_initial(key, before, words, technical):
    """Bring a strongly cued existing candidate onto page one, keeping slots 1–5."""
    if key not in ("bj", "cl") or len(words) <= 6:
        return
    clause = BREAK.split(before[-20:])[-1]
    word = None
    if key == "bj":
        if re.search(
            r"(?:手指|食指|指尖)(?:已经|轻轻|缓缓|慢慢|用力|猛地|迅速|紧紧)?扣(?:动|住|下)(?:了)?$",
            clause,
        ):
            word = "扳机"
    elif re.search(
        r"(?:用|拿|拿起)(?:一把|这把)?(?:尺子|卷尺|直尺|皮尺|游标卡尺)(?:来|进行)?$",
        clause,
    ):
        word = "测量"
    elif technical and re.search(
        r"(?:变量|参数|代码|函数)(?:内部|里面|之中|里|中)?(?:设为|改为|声明|定义|转换为)(?:一个)?(?:只读|全局|静态)?$",
        clause,
    ):
        word = "常量"
    if word and word in words:
        index = words.index(word)
        if index >= 6:
            words.insert(5, words.pop(index))
