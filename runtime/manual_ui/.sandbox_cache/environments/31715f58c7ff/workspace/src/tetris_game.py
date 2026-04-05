"""俄罗斯方块游戏实现模块。

使用pygame库实现图形界面和游戏逻辑。
"""

import pygame
import random
from typing import List, Tuple, Optional

# 初始化pygame
pygame.init()

# 游戏常量
BLOCK_SIZE: int = 30
GRID_WIDTH: int = 10
GRID_HEIGHT: int = 20
SCREEN_WIDTH: int = BLOCK_SIZE * (GRID_WIDTH + 6)
SCREEN_HEIGHT: int = BLOCK_SIZE * GRID_HEIGHT

# 颜色定义
COLORS: List[Tuple[int, int, int]] = [
    (0, 255, 255),    # I - 青色
    (255, 165, 0),    # L - 橙色
    (0, 0, 255),      # J - 蓝色
    (255, 255, 0),    # O - 黄色
    (0, 255, 0),      # S - 绿色
    (255, 0, 0),      # Z - 红色
    (128, 0, 128),    # T - 紫色
]

BLACK: Tuple[int, int, int] = (0, 0, 0)
WHITE: Tuple[int, int, int] = (255, 255, 255)
GRAY: Tuple[int, int, int] = (128, 128, 128)

# 方块形状定义
SHAPES: List[List[List[Tuple[int, int]]]] = [
    # I
    [[(0, 0), (1, 0), (2, 0), (3, 0)],
     [(1, 0), (1, 1), (1, 2), (1, 3)]],
    # L
    [[(0, 0), (1, 0), (2, 0), (2, 1)],
     [(1, 0), (1, 1), (1, 2), (2, 0)],
     [(0, 0), (0, 1), (1, 1), (2, 1)],
     [(0, 2), (1, 0), (1, 1), (1, 2)]],
    # J
    [[(0, 1), (1, 1), (2, 0), (2, 1)],
     [(1, 0), (2, 0), (2, 1), (2, 2)],
     [(0, 0), (0, 1), (1, 0), (2, 0)],
     [(0, 0), (0, 1), (0, 2), (1, 2)]],
    # O
    [[(0, 0), (0, 1), (1, 0), (1, 1)]],
    # S
    [[(0, 1), (0, 2), (1, 0), (1, 1)],
     [(0, 0), (1, 0), (1, 1), (2, 1)]],
    # Z
    [[(0, 0), (0, 1), (1, 1), (1, 2)],
     [(0, 1), (1, 0), (1, 1), (2, 0)]],
    # T
    [[(0, 1), (1, 0), (1, 1), (1, 2)],
     [(0, 0), (1, 0), (1, 1), (2, 0)],
     [(0, 0), (0, 1), (0, 2), (1, 1)],
     [(0, 1), (1, 1), (1, 2), (2, 1)]],
]


class Tetromino:
    """俄罗斯方块类。"""
    
    def __init__(self, shape_index: int) -> None:
        self.shape_index = shape_index
        self.rotation = 0
        self.x = GRID_WIDTH // 2 - 1
        self.y = 0
        self.color = COLORS[shape_index]
    
    def get_blocks(self) -> List[Tuple[int, int]]:
        """获取当前方块的所有格子位置。"""
        shape = SHAPES[self.shape_index]
        rotation_index = self.rotation % len(shape)
        return [(self.x + dx, self.y + dy) for dx, dy in shape[rotation_index]]
    
    def rotate(self) -> None:
        """旋转方块。"""
        shape = SHAPES[self.shape_index]
        self.rotation = (self.rotation + 1) % len(shape)


class TetrisGame:
    """俄罗斯方块游戏类。"""
    
    def __init__(self) -> None:
        self.grid: List[List[Optional[Tuple[int, int, int]]]] = \
            [[None for _ in range(GRID_WIDTH)] for _ in range(GRID_HEIGHT)]
        self.current_piece: Optional[Tetromino] = None
        self.next_piece: Optional[Tetromino] = None
        self.score: int = 0
        self.level: int = 1
        self.lines_cleared: int = 0
        self.game_over: bool = False
        self._spawn_piece()
    
    def _spawn_piece(self) -> None:
        """生成新的方块。"""
        if self.next_piece is None:
            self.next_piece = Tetromino(random.randint(0, len(SHAPES) - 1))
        self.current_piece = self.next_piece
        self.next_piece = Tetromino(random.randint(0, len(SHAPES) - 1))
        
        # 检查游戏是否结束
        if not self._is_valid_position():
            self.game_over = True
    
    def _is_valid_position(self, dx: int = 0, dy: int = 0, 
                           check_rotation: bool = False) -> bool:
        """检查当前位置是否有效。"""
        if self.current_piece is None:
            return False
        
        original_rotation = self.current_piece.rotation
        if check_rotation:
            self.current_piece.rotate()
        
        for x, y in self.current_piece.get_blocks():
            new_x, new_y = x + dx, y + dy
            if new_x < 0 or new_x >= GRID_WIDTH:
                if check_rotation:
                    self.current_piece.rotation = original_rotation
                return False
            if new_y >= GRID_HEIGHT:
                if check_rotation:
                    self.current_piece.rotation = original_rotation
                return False
            if new_y >= 0 and self.grid[new_y][new_x] is not None:
                if check_rotation:
                    self.current_piece.rotation = original_rotation
                return False
        
        if check_rotation:
            self.current_piece.rotation = original_rotation
        return True
    
    def move_left(self) -> bool:
        """向左移动方块。"""
        if self._is_valid_position(dx=-1):
            self.current_piece.x -= 1
            return True
        return False
    
    def move_right(self) -> bool:
        """向右移动方块。"""
        if self._is_valid_position(dx=1):
            self.current_piece.x += 1
            return True
        return False
    
    def move_down(self) -> bool:
        """向下移动方块（加速下落）。"""
        if self._is_valid_position(dy=1):
            self.current_piece.y += 1
            return True
        return False
    
    def rotate(self) -> bool:
        """旋转方块。"""
        if self.current_piece is None:
            return False
        
        original_rotation = self.current_piece.rotation
        self.current_piece.rotate()
        
        if self._is_valid_position():
            return True
        
        # 尝试墙踢
        for kick in [-1, 1, -2, 2]:
            self.current_piece.x += kick
            if self._is_valid_position():
                return True
            self.current_piece.x -= kick
        
        self.current_piece.rotation = original_rotation
        return False
    
    def drop(self) -> None:
        """直接下落到底部。"""
        while self.move_down():
            pass
        self._lock_piece()
    
    def _lock_piece(self) -> None:
        """锁定当前方块到网格。"""
        if self.current_piece is None:
            return
        
        for x, y in self.current_piece.get_blocks():
            if 0 <= y < GRID_HEIGHT and 0 <= x < GRID_WIDTH:
                self.grid[y][x] = self.current_piece.color
        
        self._clear_lines()
        self._spawn_piece()
    
    def _clear_lines(self) -> None:
        """消除填满的行。"""
        lines_to_clear = []
        for y in range(GRID_HEIGHT):
            if all(self.grid[y][x] is not None for x in range(GRID_WIDTH)):
                lines_to_clear.append(y)
        
        for y in lines_to_clear:
            del self.grid[y]
            self.grid.insert(0, [None for _ in range(GRID_WIDTH)])
        
        if lines_to_clear:
            self.lines_cleared += len(lines_to_clear)
            self.score += len(lines_to_clear) * 100 * self.level
            self.level = self.lines_cleared // 10 + 1
    
    def update(self) -> None:
        """更新游戏状态。"""
        if self.game_over:
            return
        
        if not self.move_down():
            self._lock_piece()
    
    def get_state(self) -> dict:
        """获取当前游戏状态。"""
        return {
            'grid': self.grid,
            'current_piece': self.current_piece,
            'next_piece': self.next_piece,
            'score': self.score,
            'level': self.level,
            'lines_cleared': self.lines_cleared,
            'game_over': self.game_over
        }


def main() -> None:
    """游戏主入口函数。"""
    screen = pygame.display.set_mode((SCREEN_WIDTH, SCREEN_HEIGHT))
    pygame.display.set_caption('俄罗斯方块')
    clock = pygame.time.Clock()
    font = pygame.font.Font(None, 36)
    
    game = TetrisGame()
    fall_time: int = 0
    fall_speed: int = 800
    
    running = True
    while running:
        fall_time += clock.tick(60)
        
        for event in pygame.event.get():
            if event.type == pygame.QUIT:
                running = False
            elif event.type == pygame.KEYDOWN and not game.game_over:
                if event.key == pygame.K_LEFT:
                    game.move_left()
                elif event.key == pygame.K_RIGHT:
                    game.move_right()
                elif event.key == pygame.K_DOWN:
                    game.move_down()
                elif event.key == pygame.K_UP:
                    game.rotate()
                elif event.key == pygame.K_SPACE:
                    game.drop()
            elif event.type == pygame.KEYDOWN and game.game_over:
                if event.key == pygame.K_r:
                    game = TetrisGame()
        
        if fall_time >= fall_speed and not game.game_over:
            game.update()
            fall_time = 0
            fall_speed = max(100, 800 - (game.level - 1) * 50)
        
        # 绘制游戏区域
        screen.fill(BLACK)
        
        # 绘制网格边框
        pygame.draw.rect(screen, WHITE, 
                        (0, 0, GRID_WIDTH * BLOCK_SIZE, GRID_HEIGHT * BLOCK_SIZE), 1)
        
        # 绘制已锁定的方块
        for y in range(GRID_HEIGHT):
            for x in range(GRID_WIDTH):
                if game.grid[y][x] is not None:
                    pygame.draw.rect(screen, game.grid[y][x],
                                   (x * BLOCK_SIZE, y * BLOCK_SIZE, 
                                    BLOCK_SIZE - 1, BLOCK_SIZE - 1))
        
        # 绘制当前方块
        if game.current_piece is not None:
            for x, y in game.current_piece.get_blocks():
                if y >= 0:
                    pygame.draw.rect(screen, game.current_piece.color,
                                   (x * BLOCK_SIZE, y * BLOCK_SIZE,
                                    BLOCK_SIZE - 1, BLOCK_SIZE - 1))
        
        # 绘制信息面板
        info_x = GRID_WIDTH * BLOCK_SIZE + 10
        
        score_text = font.render(f'得分: {game.score}', True, WHITE)
        screen.blit(score_text, (info_x, 20))
        
        level_text = font.render(f'等级: {game.level}', True, WHITE)
        screen.blit(level_text, (info_x, 60))
        
        lines_text = font.render(f'消行: {game.lines_cleared}', True, WHITE)
        screen.blit(lines_text, (info_x, 100))
        
        # 绘制下一个方块预览
        next_label = font.render('下一个:', True, WHITE)
        screen.blit(next_label, (info_x, 150))
        
        if game.next_piece is not None:
            for dx, dy in SHAPES[game.next_piece.shape_index][0]:
                pygame.draw.rect(screen, game.next_piece.color,
                               (info_x + dx * 20, 190 + dy * 20, 18, 18))
        
        # 游戏结束显示
        if game.game_over:
            game_over_text = font.render('游戏结束!', True, WHITE)
            screen.blit(game_over_text, (GRID_WIDTH * BLOCK_SIZE // 2 - 60, 
                                         GRID_HEIGHT * BLOCK_SIZE // 2))
            restart_text = font.render('按R重新开始', True, WHITE)
            screen.blit(restart_text, (GRID_WIDTH * BLOCK_SIZE // 2 - 80,
                                       GRID_HEIGHT * BLOCK_SIZE // 2 + 40))
        
        pygame.display.flip()
    
    pygame.quit()


if __name__ == '__main__':
    main()
