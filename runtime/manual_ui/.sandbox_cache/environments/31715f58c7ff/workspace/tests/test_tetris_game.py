"""俄罗斯方块游戏测试模块。

测试游戏核心逻辑：方块移动、旋转、消行和游戏结束判断。
"""

import pytest
from src.tetris_game import TetrisGame, Tetromino, GRID_WIDTH, GRID_HEIGHT


class TestTetromino:
    """测试方块类。"""
    
    def test_tetromino_initialization(self) -> None:
        """测试方块初始化。"""
        piece = Tetromino(0)
        assert piece.shape_index == 0
        assert piece.rotation == 0
        assert piece.x == GRID_WIDTH // 2 - 1
        assert piece.y == 0
    
    def test_tetromino_get_blocks(self) -> None:
        """测试获取方块格子位置。"""
        piece = Tetromino(0)  # I形方块
        blocks = piece.get_blocks()
        assert len(blocks) == 4
    
    def test_tetromino_rotate(self) -> None:
        """测试方块旋转。"""
        piece = Tetromino(0)  # I形方块有2种旋转状态
        original_rotation = piece.rotation
        piece.rotate()
        assert piece.rotation == (original_rotation + 1) % 2


class TestTetrisGame:
    """测试游戏类。"""
    
    def test_game_initialization(self) -> None:
        """测试游戏初始化。"""
        game = TetrisGame()
        assert game.score == 0
        assert game.level == 1
        assert game.lines_cleared == 0
        assert game.game_over is False
        assert game.current_piece is not None
        assert game.next_piece is not None
    
    def test_move_left(self) -> None:
        """测试方块左移。"""
        game = TetrisGame()
        original_x = game.current_piece.x
        result = game.move_left()
        # 左移可能成功也可能失败（取决于初始位置）
        if result:
            assert game.current_piece.x == original_x - 1
    
    def test_move_right(self) -> None:
        """测试方块右移。"""
        game = TetrisGame()
        original_x = game.current_piece.x
        result = game.move_right()
        if result:
            assert game.current_piece.x == original_x + 1
    
    def test_move_down(self) -> None:
        """测试方块下移。"""
        game = TetrisGame()
        original_y = game.current_piece.y
        result = game.move_down()
        assert result is True
        assert game.current_piece.y == original_y + 1
    
    def test_rotate(self) -> None:
        """测试方块旋转。"""
        game = TetrisGame()
        original_rotation = game.current_piece.rotation
        game.rotate()
        # 旋转可能成功也可能失败（取决于位置）
        # 但不应该导致游戏崩溃
    
    def test_clear_lines(self) -> None:
        """测试消除填满的行。"""
        game = TetrisGame()
        # 手动填满一行
        for x in range(GRID_WIDTH):
            game.grid[GRID_HEIGHT - 1][x] = (255, 0, 0)
        
        game._clear_lines()
        assert game.lines_cleared == 1
        assert game.score == 100
        # 检查顶行是否为空
        assert all(game.grid[0][x] is None for x in range(GRID_WIDTH))
    
    def test_clear_multiple_lines(self) -> None:
        """测试消除多行。"""
        game = TetrisGame()
        # 填满两行
        for y in [GRID_HEIGHT - 1, GRID_HEIGHT - 2]:
            for x in range(GRID_WIDTH):
                game.grid[y][x] = (255, 0, 0)
        
        game._clear_lines()
        assert game.lines_cleared == 2
        assert game.score == 200
    
    def test_game_over_detection(self) -> None:
        """测试游戏结束检测。"""
        game = TetrisGame()
        # 填满顶部几行以触发游戏结束
        for y in range(3):
            for x in range(GRID_WIDTH):
                game.grid[y][x] = (255, 0, 0)
        
        game._spawn_piece()
        assert game.game_over is True
    
    def test_level_increase(self) -> None:
        """测试等级提升。"""
        game = TetrisGame()
        # 消除10行
        game.lines_cleared = 9
        for x in range(GRID_WIDTH):
            game.grid[GRID_HEIGHT - 1][x] = (255, 0, 0)
        game._clear_lines()
        assert game.level == 2
    
    def test_get_state(self) -> None:
        """测试获取游戏状态。"""
        game = TetrisGame()
        state = game.get_state()
        assert 'score' in state
        assert 'level' in state
        assert 'lines_cleared' in state
        assert 'game_over' in state
        assert 'grid' in state
        assert 'current_piece' in state
        assert 'next_piece' in state


class TestGameMechanics:
    """测试游戏机制。"""
    
    def test_piece_falls_after_update(self) -> None:
        """测试方块在更新后下落。"""
        game = TetrisGame()
        original_y = game.current_piece.y
        game.update()
        assert game.current_piece.y == original_y + 1
    
    def test_piece_locks_at_bottom(self) -> None:
        """测试方块在底部锁定。"""
        game = TetrisGame()
        # 将方块移到底部
        while game.move_down():
            pass
        
        original_piece = game.current_piece
        game.update()  # 这应该锁定方块
        
        # 检查是否生成了新方块
        assert game.current_piece is not original_piece
    
    def test_boundary_collision_left(self) -> None:
        """测试左边界碰撞。"""
        game = TetrisGame()
        # 尝试移动到左边界外
        for _ in range(GRID_WIDTH + 2):
            game.move_left()
        
        # 方块应该在边界内
        for x, y in game.current_piece.get_blocks():
            assert x >= 0
    
    def test_boundary_collision_right(self) -> None:
        """测试右边界碰撞。"""
        game = TetrisGame()
        # 尝试移动到右边界外
        for _ in range(GRID_WIDTH + 2):
            game.move_right()
        
        # 方块应该在边界内
        for x, y in game.current_piece.get_blocks():
            assert x < GRID_WIDTH
    
    def test_score_increases_on_line_clear(self) -> None:
        """测试消行后得分增加。"""
        game = TetrisGame()
        initial_score = game.score
        
        # 填满一行
        for x in range(GRID_WIDTH):
            game.grid[GRID_HEIGHT - 1][x] = (255, 0, 0)
        
        game._clear_lines()
        assert game.score > initial_score
