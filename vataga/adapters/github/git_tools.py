"""The git calls of the engine's code host."""
import subprocess

# what GitHub writes when it does not take a push for what its commits hold (a secret, a file too large), not for where it goes
CONTENT_REFUSALS = ("Push cannot contain secrets", "error: GH001:")


def git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True).stdout.strip()
