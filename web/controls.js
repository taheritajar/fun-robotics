"use strict";

const hold = location.pathname !== "/";
const keys = new Set();
const speed = document.getElementById("speed");
const feedback = document.getElementById("status");
let restarting = false;
let desired = [0, 0];
let sending = false;
let pending = false;

speed.oninput = () => {
  document.getElementById("speedlabel").textContent = speed.value + "%";
};

function drive(left, right) {
  if (restarting) return;
  desired = [left, right];
  send();
}

function stopDriving() {
  keys.clear();
  drive(0, 0);
}

// Serialize requests and send a queued stop as soon as the current request ends.
async function send() {
  if (restarting) return;
  if (sending) {
    pending = true;
    return;
  }
  sending = true;
  const scale = Number(speed.value) / 100;
  const [left, right] = desired.map(value => value * scale);
  const target = left || right ? `/set/${left}/${right}` : "/off";
  try {
    const response = await fetch(target, {
      cache: "no-store",
      signal: AbortSignal.timeout(500)
    });
    feedback.textContent = await response.text();
    if (!response.ok) {
      desired = [0, 0];
      keys.clear();
    }
  } catch {
    desired = [0, 0];
    keys.clear();
    feedback.textContent = "Connection lost. Motor commands expire automatically.";
  } finally {
    sending = false;
    if (pending) {
      pending = false;
      send();
    }
  }
}

setInterval(() => {
  if (desired.some(Boolean) && !sending) send();
}, 150);

for (const button of document.querySelectorAll("[data-drive]")) {
  const direction = button.dataset.drive.split(",").map(Number);
  if (hold) {
    button.onpointerdown = event => {
      event.preventDefault();
      button.setPointerCapture(event.pointerId);
      drive(...direction);
    };
    button.onpointerup = button.onpointercancel = button.onlostpointercapture = stopDriving;
  } else {
    button.onclick = () => drive(...direction);
  }
}
document.getElementById("stop").onclick = stopDriving;

function handleArrow(event) {
  if (!event.key.startsWith("Arrow")) return;
  event.preventDefault();
  if (event.type === "keydown") keys.add(event.key);
  else keys.delete(event.key);

  const up = keys.has("ArrowUp");
  const down = keys.has("ArrowDown");
  const turn = Number(keys.has("ArrowRight")) - Number(keys.has("ArrowLeft"));
  if (up && down) return drive(0, 0);
  if (!up && !down) return drive(turn, -turn);

  const forward = up ? 1 : -1;
  drive(forward * (turn < 0 ? 0.1 : 1), forward * (turn > 0 ? 0.1 : 1));
}

if (hold) {
  addEventListener("keydown", handleArrow);
  addEventListener("keyup", handleArrow);
}
addEventListener("blur", stopDriving);
document.addEventListener("visibilitychange", () => {
  if (document.hidden) stopDriving();
});
addEventListener("pagehide", () => {
  desired = [0, 0];
  keys.clear();
  fetch("/off", {keepalive: true}).catch(() => {});
});

document.getElementById("photo").onclick = async () => {
  try {
    const response = await fetch("/photo");
    feedback.textContent = await response.text();
  } catch {
    feedback.textContent = "Photo request failed";
  }
};

async function refreshBattery() {
  const battery = document.getElementById("battery");
  try {
    const response = await fetch("/battery");
    const reading = await response.text();
    battery.textContent = reading ? reading + " (last stopped reading)" : "";
  } catch {
    battery.textContent = "";
  }
}

refreshBattery();
setInterval(refreshBattery, 5000);
send();

const restart = document.getElementById("restart");
const restartStatus = document.getElementById("restart-status");

restart.onclick = async () => {
  stopDriving();
  if (!confirm("Stop the motors, pull the latest code and restart Fun-Robotics?")) return;
  restarting = true;
  document.querySelectorAll("button, input").forEach(control => control.disabled = true);
  const instance = restart.dataset.instance;
  restartStatus.textContent = "Updating and restarting...";
  try {
    const response = await fetch("/restart", {
      method: "POST",
      headers: {"X-Fun-Robotics-Instance": instance},
      signal: AbortSignal.timeout(5000)
    });
    if (!response.ok) {
      restartStatus.textContent = await response.text();
      return;
    }
  } catch {
    // Shutdown may close the connection before the reply arrives.
  }
  for (let attempt = 0; attempt < 45; attempt++) {
    await new Promise(resolve => setTimeout(resolve, 1000));
    try {
      const response = await fetch("/instance", {
        cache: "no-store", signal: AbortSignal.timeout(1000)
      });
      if (response.ok && await response.text() !== instance) {
        location.reload();
        return;
      }
    } catch {
      // The server is offline during git pull and camera startup.
    }
  }
  restartStatus.textContent = "Restart not confirmed. Check the Pi and reload this page.";
};
