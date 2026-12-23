"""關閉影片後檔案不能被待命的新程序鎖住（只在 Windows 有意義）。

執行：python tests/test_file_release.py
"""
import os, sys, tempfile, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from playcut.procutil import delete_blocked, hard_exit, spawn_detached

ME = os.path.abspath(__file__)

if sys.argv[1:] == ["standby"]:          # 扮演在系統匣待命的新程序
    Path(os.environ["FR_FLAG"]).write_text("up")
    time.sleep(4)
    sys.exit()

if sys.argv[1:] == ["player"]:           # 扮演播過影片的舊程序
    fd = os.open(os.environ["FR_VIDEO"], os.O_RDONLY)
    os.set_inheritable(fd, True)         # 模擬 shell 外掛用可繼承的方式開檔
    assert spawn_detached([ME, "standby"])
    hard_exit(7)

if sys.platform != "win32":
    print("略過：只有 Windows 需要測")
    sys.exit()

import subprocess
tmp = Path(tempfile.mkdtemp(prefix="fp_rel_"))
video, flag = tmp / "影片 a.mp4", tmp / "flag"
video.write_bytes(b"x")
ok = True
def check(n, c):
    global ok; ok &= bool(c); print("OK  " if c else "FAIL", n)

with open(video, "rb"):
    check("開著的檔案偵測得到", delete_blocked(str(video)))
r = subprocess.run([sys.executable, ME, "player"],
                   env={**os.environ, "FR_VIDEO": str(video), "FR_FLAG": str(flag)})
check("舊程序立刻結束", r.returncode == 7)
for _ in range(60):
    if flag.exists():
        break
    time.sleep(0.05)
check("待命程序已啟動", flag.exists())
check("待命程序沒有鎖住影片", not delete_blocked(str(video)))
video.unlink()
check("影片可以刪除", not video.exists())
sys.exit(0 if ok else 1)
