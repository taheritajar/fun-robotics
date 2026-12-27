const camera = document.getElementById("camera");
let retry;

function connectCamera() {
  clearTimeout(retry);
  if (document.hidden) {
    camera.removeAttribute("src");
  } else {
    camera.src = "/camera.mjpg?" + Date.now();
  }
}

camera.onerror = () => {
  if (!document.hidden) retry = setTimeout(connectCamera, 1000);
};
document.addEventListener("visibilitychange", connectCamera);
connectCamera();
