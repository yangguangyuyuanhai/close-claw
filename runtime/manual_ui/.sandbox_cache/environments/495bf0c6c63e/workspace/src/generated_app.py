"""俄罗斯方块游戏实现。

使用Python标准库实现的俄罗斯方块游戏。
核心功能：方块下落、移动、旋转、消行、触顶游戏结束。
"""

import random
import sys
import time
import threading

# 游戏常量
BOARD_WIDTH = 10
BOARD_HEIGHT = 20

# 方块形状定义 (I
