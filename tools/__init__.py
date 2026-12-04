"""工具包：import 这些模块 = 向 registry 注册工具（注册是唯一允许的导入副作用）。"""

from . import files, state, tasks, shell, skills, web  # noqa: F401
