"""俄罗斯方块游戏核心模块。

实现了俄罗斯方块的核心逻辑、渲染和用户输入处理。
"""
import pygame
import random
from typing import List, Tuple, Optional

# 初始化pygame
pygame.init()

# 常量定义
BLOCK_SIZE = 30
GRID_WIDTH = 10
GRID_HEIGHT = 20
SCREEN_WIDTH = GRID_WIDTH * BLOCK_SIZE
SCREEN_HEIGHT = GRID_HEIGHT * BLOCK_SIZE

# 颜色定义
COLORS = [
    (0, 255, 255),    # I - 青色
    (255, 165, 0),    # L - 橙色
    (0, 0, 255),      # J - 蓝色
    (255, 255, 0),    # O - 黄色
    (0, 255, 0),      # S - 绿色
    (255, 0, 0),      # Z - 红色
    (128, 0, 128),    # T - 紫色
]

# 方块形状定义
SHAPES = [
    [[1, 1, 1, 1]],  # I
    [[1, 0, 0], [1, 1, 1]],  # L
    [[0, 0, 1], [1, 1, 1]],  # J
    [[1, 1], [1, 1]],  # O
    [[0, 1, 1], [1, 1, 0]],  # S
    [[1, 1, 0], [0, 1, 1]],  # Z
    [[0, 1, 0], [1, 1, 1]],  # T
]


class Tetromino:
    """俄罗斯方块形状类。"""
    
    def __init__(self, x: int, y: int, shape_idx: Optional[int] = None):
        self.x = x
        self.y = y
        if shape_idx is None:
            shape_idx = random.randint(0, len(SHAPES) - 1)
        self.shape_idx = shape_idx
        self.shape = [row[:] for row in SHAPES[shape_idx]]
        self.color = COLORS[shape_idx]
    
    def rotate(self) -> None:
        """顺时针旋转方块。"""
        rows = len(self.shape)
        cols = len(self.shape[0])
        self.shape = [[self.shape[rows - 1 - j][i] for j in range(rows)] for i in range(cols)]


class TetrisGame:
    """俄罗斯方块游戏类。"""
    
    def __init__(self, width: int = GRID_WIDTH, height: int = GRID_HEIGHT):
        self.width = width
        self.height = height
        self.grid: List[List[Optional[Tuple[int, int, int]]]] = [[None for _ in range(width)] for _ in range(height)]
        self.current_piece: Optional[Tetromino] = None
        self.game_over = False
        self.score = 0
        self.screen: Optional[pygame.Surface] = None
        self.clock: Optional[pygame.time.Clock] = None
        self._spawn_piece()
    
    def _spawn_piece(self) -> None:
        """生成新的方块。"""
        self.current_piece = Tetromino(self.width // 2 - 1, 0)
        if self._check_collision(self.current_piece, self.current_piece.x, self.current_piece.y):
            self.game_over = True
    
    def _check_collision(self, piece: Tetromino, new_x: int, new_y: int) -> bool:
        """检查方块是否发生碰撞。"""
        for row_idx, row in enumerate(piece.shape):
            for col_idx, cell in enumerate(row):
                if cell:
                    x = new_x + col_idx
                    y = new_y + row_idx
                    if x < 0 or x >= self.width or y >= self.height:
                        return True
                    if y >= 0 and self.grid[y][x] is not None:
                        return True
        return False
    
    def _lock_piece(self) -> None:
        """锁定当前方块到网格中。"""
        if self.current_piece is None:
            return
        for row_idx, row in enumerate(self.current_piece.shape):
            for col_idx, cell in enumerate(row):
                if cell:
                    x = self.current_piece.x + col_idx
                    y = self.current_piece.y + row_idx
                    if 0 <= y < self.height and 0 <= x < self.width:
                        self.grid[y][x] = self.current_piece.color
        self._clear_lines()
        self._spawn_piece()
    
    def _clear_lines(self) -> None:
        """清除已填满的行。"""
        lines_cleared = 0
        new_grid = []
        for row in self.grid:
            if all(cell is not None for cell in row):
                lines_cleared += 1
            else:
                new_grid.append(row)
        while len(new_grid) < self.height:
            new_grid.insert(0, [None for _ in range(self.width)])
        self.grid = new_grid
        self.score += lines_cleared * 100
    
    def move_left(self) -> bool:
        """向左移动方块。"""
        if self.current_piece and not self.game_over:
            if not self._check_collision(self.current_piece, self.current_piece.x - 1, self.current_piece.y):
                self.current_piece.x -= 1
                return True
        return False
    
    def move_right(self) -> bool:
        """向右移动方块。"""
        if self.current_piece and not self.game_over:
            if not self._check_collision(self.current_piece, self.current_piece.x + 1, self.current_piece.y):
                self.current_piece.x += 1
                return True
        return False
    
    def move_down(self) -> bool:
        """向下移动方块。"""
        if self.current_piece and not self.game_over:
            if not self._check_collision(self.current_piece, self.current_piece.x, self.current_piece.y + 1):
                self.current_piece.y += 1
                return True
            else:
                self._lock_piece()
        return False
    
    def rotate_piece(self) -> bool:
        """旋转当前方块。"""
        if self.current_piece and not self.game_over:
            original_shape = [row[:] for row in self.current_piece.shape]
            self.current_piece.rotate()
            if self._check_collision(self.current_piece, self.current_piece.x, self.current_piece.y):
                self.current_piece.shape = original_shape
                return False
            return True
        return False
    
    def drop_piece(self) -> None:
        """直接落下方块。"""
        while self.move_down():
            pass
    
    def init_display(self) -> None:
        """初始化显示窗口。"""
        self.screen = pygame.display.set_mode((SCREEN_WIDTH, SCREEN_HEIGHT))
        pygame.display.set_caption('俄罗斯方块')
        self.clock = pygame.time.Clock()
    
    def render(self) -> None:
        """渲染游戏画面。"""
        if self.screen is None:
            return
        self.screen.fill((0, 0, 0))
        
        # 绘制已锁定的方块
        for y, row in enumerate(self.grid):
            for x, cell in enumerate(row):
                if cell:
                    rect = pygame.Rect(x * BLOCK_SIZE, y * BLOCK_SIZE, BLOCK_SIZE - 1, BLOCK_SIZE - 1)
                    pygame.draw.rect(self.screen, cell, rect)
        
        # 绘制当前方块
        if self.current_piece:
            for row_idx, row in enumerate(self.current_piece.shape):
                for col_idx, cell in enumerate(row):
                    if cell:
                        x = (self.current_piece.x + col_idx) * BLOCK_SIZE
                        y = (self.current_piece.y + row_idx) * BLOCK_SIZE
                        rect = pygame.Rect(x, y, BLOCK_SIZE - 1, BLOCK_SIZE - 1)
                        pygame.draw.rect(self.screen, self.current_piece.color, rect)
        
        pygame.display.flip()
    
    def run(self) -> None:
        """运行游戏主循环。"""
        self.init_display()
        fall_time = 0
        fall_speed = 500
        
        while not self.game_over:
            for event in pygame.event.get():
                if event.type == pygame.QUIT:
                    self.game_over = True
                elif event.type == pygame.KEYDOWN:
                    if event.key == pygame.K_LEFT:
                        self.move_left()
                    elif event.key == pygame.K_RIGHT:
                        self.move_right()
                    elif event.key == pygame.K_DOWN:
                        self.move_down()
                    elif event.key == pygame.K_UP:
                        self.rotate_piece()
                    elif event.key == pygame.K_SPACE:
                        self.drop_piece()
            
            if self.clock:
                fall_time += self.clock.tick(60)
            
            if fall_time >= fall_speed:
                self.move_down()
                fall_time = 0
            
            self.render()
        
        pygame.quit()


def main() -> str:
    """游戏入口函数。"""
    game = TetrisGame()
    game.run()
    return f'游戏结束，得分: {game.score}'


if __name__ == '__main__':
    main()
