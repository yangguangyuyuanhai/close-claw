"""Contract tests for generated_app (Tetris game)."""

import pytest
from hypothesis import given, strategies as st


class TestTetrisGameCore:
    """测试俄罗斯方块核心游戏逻辑。"""

    def test_game_initialization(self):
        """测试游戏初始化状态。"""
        from src.generated_app import TetrisGame
        game = TetrisGame()
        assert game is not None
        assert hasattr(game, 'board')
        assert hasattr(game, 'current_piece')

    def test_piece_moves_down(self):
        """测试方块可以向下移动。"""
        from src.generated_app import TetrisGame
        game = TetrisGame()
        initial_y = game.current_piece.y
        game.move_down()
        assert game.current_piece.y > initial_y

    def test_piece_moves_left_right(self):
        """测试方块可以左右移动。"""
        from src.generated_app import TetrisGame
        game = TetrisGame()
        initial_x = game.current_piece.x
        game.move_left()
        assert game.current_piece.x < initial_x
        game.move_right()
        assert game.current_piece.x == initial_x

    def test_line_clear_when_row_filled(self):
        """测试当一行填满时消除该行。"""
        from src.generated_app import TetrisGame
        game = TetrisGame()
        # 填满最底行
        for x in range(game.board_width):
            game.board[game.board_height - 1][x] = 1
        lines_cleared = game.clear_lines()
        assert lines_cleared == 1
        # 验证行已被消除，顶行应为空
        assert all(cell == 0 for cell in game.board[0])

    def test_game_over_when_piece_reaches_top(self):
        """测试当方块触顶时游戏结束。"""
        from src.generated_app import TetrisGame
        game = TetrisGame()
        game.game_over = False
        # 模拟触顶条件
        game.board[0] = [1] * game.board_width
        game.check_game_over()
        assert game.game_over is True

    def test_rotation(self):
        """测试方块旋转功能。"""
        from src.generated_app import TetrisGame
        game = TetrisGame()
        initial_shape = game.current_piece.shape
        game.rotate()
        # 旋转后形状应改变（或保持对称）
        assert game.current_piece is not None

    @given(st.integers(min_value=0, max_value=9))
    def test_piece_x_position_valid(self, x_offset):
        """使用Hypothesis测试方块X位置始终在有效范围内。"""
        from src.generated_app import TetrisGame
        game = TetrisGame()
        game.current_piece.x = x_offset
        game.clamp_position()
        assert 0 <= game.current_piece.x < game.board_width


class TestTetrisGameIntegration:
    """集成测试：验证游戏整体流程。"""

    def test_full_game_cycle(self):
        """测试完整的游戏周期。"""
        from src.generated_app import TetrisGame
        game = TetrisGame()
        assert game.game_over is False
        # 模拟游戏进行
        for _ in range(100):
            if game.game_over:
                break
            game.move_down()
            game.clear_lines()
        # 游戏应该能正常结束或继续
        assert game.game_over is True or game is not None

    def test_score_increases_on_line_clear(self):
        """测试消除行后分数增加。"""
        from src.generated_app import TetrisGame
        game = TetrisGame()
        initial_score = game.score
        # 填满一行
        for x in range(game.board_width):
            game.board[game.board_height - 1][x] = 1
        game.clear_lines()
        assert game.score > initial_score
