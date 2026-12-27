r"""
Put the demo on Hugging Face Spaces, or update it to match this folder.

NOT USED YET: since late 2026, Docker Spaces need a Hugging Face PRO account ($9/month); on a
free account, creating the Space fails with "402 Payment Required". The free option is the
laptop link instead (deploy/go_live.py). This script is ready for the day you get PRO.

Once, log in with a Hugging Face "Write" token (you paste it; it's saved on this laptop):
    .venv\Scripts\hf auth login
Then, whenever the live demo should catch up with your code:
    .venv\Scripts\python deploy\huggingface\publish.py

What a Space is: a git repository on huggingface.co that Hugging Face builds into a container
and runs. It needs two files at its top level: a Dockerfile, and a README.md whose
header says "this is a Docker app on port 7860". Our project already has a Dockerfile and a
README for GitHub, so this script uploads the Space's own versions of those two (from this
folder) in their place, plus only the code the app needs: no tests, labs, notes or .env.
(The Dockerfile itself is the one-box demo container in deploy/, the same one the laptop link runs.)

The secrets (the Groq key and the access code) are NOT uploaded: you add them yourself in the
Space's Settings, where Hugging Face hands them to the container as environment variables.
"""

import argparse
from pathlib import Path

from huggingface_hub import CommitOperationAdd, CommitOperationDelete, HfApi

HERE = Path(__file__).resolve().parent
DEPLOY = HERE.parent
PROJECT = HERE.parents[1]
SPACE_NAME = "voice-ai-receptionist-hindi-english"  # the same name as the GitHub repository
GITHUB_URL = "https://github.com/devvrxtdxt/voice-ai-receptionist-hindi-english"
CODE_FOLDERS = ["voicebot", "clinic", "db", "knowledge"]
# Path in the Space -> file on this laptop. (start.sh keeps its path, so the Dockerfile
# works the same here and on Hugging Face.)
SINGLE_FILES = {
    "Dockerfile": DEPLOY / "Dockerfile",
    "requirements.txt": PROJECT / "requirements.txt",
    "deploy/start.sh": DEPLOY / "start.sh",
}


def files_to_upload() -> dict[str, Path]:
    files = dict(SINGLE_FILES)
    for folder in CODE_FOLDERS:
        for path in sorted((PROJECT / folder).rglob("*")):
            if path.is_file() and "__pycache__" not in path.parts:
                files[path.relative_to(PROJECT).as_posix()] = path
    return files


def main() -> None:
    parser = argparse.ArgumentParser(description="Publish the live demo to Hugging Face Spaces.")
    parser.add_argument("--name", default=SPACE_NAME, help=f"the Space's name (default {SPACE_NAME})")
    args = parser.parse_args()

    api = HfApi()  # uses the token that "hf auth login" saved
    user = api.whoami()["name"]
    repo_id = f"{user}/{args.name}"
    # The first time, this creates the Space (public, Docker). After that it does nothing.
    api.create_repo(repo_id, repo_type="space", space_sdk="docker", exist_ok=True)
    app_url = getattr(api.space_info(repo_id), "host", None) or f"https://huggingface.co/spaces/{repo_id}"

    files = files_to_upload()
    operations = [CommitOperationAdd(path_in_repo=name, path_or_fileobj=str(path)) for name, path in files.items()]
    # The Space's front page, with its two links filled in.
    readme = (HERE / "README.md").read_text(encoding="utf-8")
    readme = readme.replace("APP_URL", app_url).replace("GITHUB_URL", GITHUB_URL)
    operations.append(CommitOperationAdd(path_in_repo="README.md", path_or_fileobj=readme.encode("utf-8")))
    # Files deleted or renamed here must disappear from the Space too
    # (.gitattributes is Hugging Face's own file).
    keep = set(files) | {"README.md", ".gitattributes"}
    stale = [name for name in api.list_repo_files(repo_id, repo_type="space") if name not in keep]
    operations += [CommitOperationDelete(path_in_repo=name) for name in stale]

    print(f"Uploading {len(files) + 1} files to {repo_id}"
          + (f" and removing {len(stale)} old ones" if stale else "") + "...")
    api.create_commit(repo_id, repo_type="space", operations=operations,
                      commit_message="Update the demo from My-Project")
    print("Done. Hugging Face is building it now (10 to 15 minutes the first time).")
    print(f"  Space page (build logs, settings): https://huggingface.co/spaces/{repo_id}")
    print(f"  The app on its own page:           {app_url}")


if __name__ == "__main__":
    main()
