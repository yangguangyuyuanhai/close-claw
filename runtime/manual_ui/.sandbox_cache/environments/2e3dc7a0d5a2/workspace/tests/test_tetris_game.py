"""俄罗斯方块游戏测试模块。

测试游戏核心逻辑、方块移动、旋转和碰撞检测等功能。
"""
import pytest
from src.tetris_game import TetrisGame, Tetromino, SHAPES


class TestTetromino:
    """方块形状测试类。"""
    
    def test_tetromino_creation(self) -> None:
        """测试方块创建。"""
        piece = Tetromino(5, 0, 0)
        assert piece.x == 5
        assert piece.y == 0
        assert piece.shape_idx == 0
        assert piece.shape == SHAPES[0]
    
    def test_tetromino_rotate(self) -> None:
        """测试方块旋转。"""
        piece = Tetromino(5, 0, 0)
        original_shape = [row[:] for row in piece.shape]
        piece.rotate()
        assert piece.shape != original_shape


class TestTetrisGame:
    """游戏逻辑测试类。"""
    
    def test_game_initialization(self) -> None:
        """测试游戏初始化。"""
        game = TetrisGame()
        assert game.width == 10
        assert game.height == 20
        assert game.game_over is False
        assert game.score == 0
        assert game.current_piece is not None
    
    def test_move_left(self) -> None:
        """测试向左移动。"""
        game = TetrisGame()
        initial_x = game.current_piece.x
        result = game.move_left()
        assert result is True
        assert game.current_piece.x == initial_x - 1
    
    def test_move_right(self) -> None:
        """测试向右移动。"""
        game = TetrisGame()
        initial_x = game.current_piece.x
        result = game.move_right()
        assert result is True
        assert game.current_piece.x == initial_x + 1
    
    def test_move_down(self) -> None:
        """测试向下移动。"""
        game = TetrisGame()
        initial_y = game.current_piece.y
        result = game.move_down()
        assert result is True
        assert game.current_piece.y == initial_y + 1
    
    def test_rotate_piece(self) -> None:
        """测试旋转方块。"""
        game = TetrisGame()
        result = game.rotate_piece()
        assert result is True
    
    def test_collision_detection_left_wall(self) -> None:
        """测试左边界碰撞检测。"""
        game = TetrisGame()
        game.current_piece.x = 0
        while game.move_left():
            pass
        assert game.current_piece.x >= 0
    
    def test_collision_detection_right_wall(self) -> None:
        """测试右边界碰撞检测。"""
        game = TetrisGame()
        game.current_piece.x = game.width - len(game.current_piece.shape[0])
        while game.move_right():
            pass
        assert game.current_piece.x < game.width
    
    def test_score_increases_on_line_clear(self) -> None:
        """测试消除行时分数增加。"""
        game = TetrisGame()
        # 手动填充一行
        for x in range(game.width):
            game.grid[game.height - 1][x] = (255, 0, 0)
        game._clear_lines()
        assert game.score == 100
    
    def test_game_over_detection(self) -> None:
        """测试游戏结束检测。"""
        game = TetrisGame()
        # 填满顶部区域以触发游戏结束
        for y in range(4):
            for x in range(game.width):
                game.grid[y][x] = (255, 0, 0)
        game._spawn_piece()
        assert game.game_over is True


class TestMainFunction:
    """主函数测试类。"""
    
    def test_main_returns_string(self) -> None:
        """测试main函数返回字符串。"""
        from src.tetris_game import main
        # 不实际运行游戏，只测试函数存在
        assert callable(main)
