"""Many short uploads at once from a Wi-Fi client, each a new connection for the device to accelerate."""

import re
import subprocess

WORKERS = 24
UPLOAD_BYTES = 3000000

SCRIPT = """
end=$(( $(date +%s) + {seconds} ))
for worker in $(seq {workers}); do
    (
        while [ $(date +%s) -lt $end ]; do
            head -c {size} /dev/zero | curl -4 -s -m 8 -o /dev/null -w '%{{http_code}}\\n' \
                -H 'Content-Type: application/octet-stream' --data-binary @- '{url}'
        done
    ) &
done
wait
"""


class LoadError(Exception):
    """The client could not be reached or could not run the load."""


def upload_from(client, url, seconds):
    """(uploads, how many of them succeeded) after `seconds` of load from `client`, an SSH destination."""
    script = SCRIPT.format(seconds=seconds, workers=WORKERS, size=UPLOAD_BYTES, url=url)
    try:
        done = subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", client, "sh -s"],
                              input=script, capture_output=True, text=True, timeout=seconds + 60)
    except subprocess.TimeoutExpired as error:
        raise LoadError(f"{client} did not finish the load") from error
    codes = re.findall(r"^\d{3}$", done.stdout, re.M)
    if not codes:
        said = done.stderr.strip().splitlines()
        raise LoadError(f"{client} ran no upload: {said[-1] if said else 'no output'}")
    return len(codes), codes.count("200")
