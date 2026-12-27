const camera = document.getElementById("camera");
let refreshTimer;

function refreshCamera() {
  clearTimeout(refreshTimer);
  refreshTimer = setTimeout(() => {
    camera.src = "/cam.jpg?" + Date.now();
  }, 500);
}

camera.onload = camera.onerror = refreshCamera;
if (camera.complete) refreshCamera();
