"""SD 뼈대(pose row --heads) 자체 검사.  실행: python3 tests/test_pose_heads.py"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from vnlib import spritesheet as sh  # noqa: E402


def spans():
    p = sh.frame_points("idle", "down", 0.0)  # 18점: 코 0, 목 1, 오른발목 10, 오른귀 16, 왼귀 17
    return abs(p[17][0] - p[16][0]), p[10][1] - p[1][1]


def test_pose_heads():
    ear0, body0 = spans()
    sh.set_heads(2.5)
    ear1, body1 = spans()
    sh.set_heads(4.0)  # reset closer to normal or restore default
    sh.HEAD, sh.TORSO, sh.THIGH, sh.SHIN, sh.UPPER, sh.FORE = 1.0, 0.31, 0.24, 0.23, 0.15, 0.14
    assert ear1 > ear0 * 2 and body1 < body0 * 0.85, (ear0, ear1, body0, body1)  # 머리는 두 배 넘게 넓어지고 목 아래는 짧아진다
    try:
        sh.set_heads(8)
        raise AssertionError("범위 밖 등신을 받았습니다")
    except sh.SheetError:
        pass


if __name__ == "__main__":
    test_pose_heads()
    print("pose heads ok")
