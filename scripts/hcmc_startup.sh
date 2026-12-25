#!/usr/bin/env bash
# Build the private startup payload locally. Only the enumerated files go to GCE.
set -euo pipefail
umask 077
target=${1:?Specify a new scratch file for the generated script}
base=$(mktemp -d)
trap 'rm -rf -- "$base"' EXIT
mkdir -p "$base/soundscape"
for module in extract_gps extract_exif utils; do
    git -C ../soundscape show "d7f42e94a3713d0b84db0c493714fbe2edbc16f3:src/soundscape/$module.py" > "$base/soundscape/$module.py"
done
cp scripts/{00_process_videos,04_build_gps_index,06_assign_frame_gps,gopro_gps,hcmc_batch,hcmc_extract,hcmc_layout,hcmc_sound}.py data/hcmc/video_manifest.csv "$base/"
{
cat <<'HEAD'
#!/bin/bash
set -euo pipefail
umask 077
trap 'echo "HCMC exit=$?"; shutdown -h now' EXIT
export DEBIAN_FRONTEND=noninteractive
apt-get -qq update
apt-get install -yqq --no-install-recommends ca-certificates curl unzip ffmpeg libimage-exiftool-perl python3-pandas python3-pil python3-tqdm python3-yaml python3-venv
mkdir -p /var/lib/hcmc
cd /var/lib/hcmc
python3 -m venv --system-site-packages env
env/bin/pip install --only-binary=:all: pyarrow
curl -fsSLO --retry 3 https://downloads.rclone.org/v1.73.2/rclone-v1.73.2-linux-amd64.zip
echo '00a1d8cb85552b7b07bb0416559b2e78fcf9c6926662a52682d81b5f20c90535  rclone-v1.73.2-linux-amd64.zip' | sha256sum -c -
unzip -qo rclone-v1.73.2-linux-amd64.zip '*/rclone'
install -m 755 rclone-v1.73.2-linux-amd64/rclone /usr/local/bin/rclone
export RCLONE_CONFIG_INPUT_TYPE=drive RCLONE_CONFIG_OUTPUT_TYPE=drive
export RCLONE_CONFIG_INPUT_ENV_AUTH=true RCLONE_CONFIG_OUTPUT_ENV_AUTH=true
export RCLONE_CONFIG_INPUT_SCOPE=drive.readonly RCLONE_CONFIG_OUTPUT_SCOPE=drive
export RCLONE_CONFIG_INPUT_ROOT_FOLDER_ID=1MPJWsktnledj9e2YrEwP_Lg8aFZJLzCb
export RCLONE_CONFIG_OUTPUT_ROOT_FOLDER_ID=1tt1JBVQvV7kyYEu80Q2K8mbcOOl6NlPc
# The worker is a folder guest. Specifying team_drive would list the
# shared drive as a member instead of querying just the shared folders.
export RCLONE_CONFIG=/dev/null
base64 -d <<'PAYLOAD' | tar xzf -
HEAD
COPYFILE_DISABLE=1 tar -C "$base" -czf - . | base64 | fold -w 76
echo
cat <<'TAIL'
PAYLOAD
exiftool -ver
rclone version
env/bin/python -c 'import pandas, pyarrow, PIL, hcmc_batch, soundscape.extract_gps'
rclone lsf output: --files-only | grep -Fx catalog.csv
rclone lsf input: --dirs-only | grep -Fx day_1_11_25_2026/
echo 'HCMC Drive read checks passed'
env/bin/python -u hcmc_batch.py --source input: --dest output:
TAIL
} > "$target"
test "$(wc -c < "$target")" -lt 262144
bash -n "$target"
