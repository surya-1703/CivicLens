const photoInput = document.querySelector("#report-photo");
const photoPreview = document.querySelector("#photo-preview");
const photoPreviewImage = document.querySelector("#photo-preview-image");
const photoPreviewName = document.querySelector("#photo-preview-name");
const photoError = document.querySelector("#photo-error");
const allowedExtensions = new Set(["jpg", "jpeg", "png", "webp"]);
let previewUrl;

if (photoInput) {
  photoInput.addEventListener("change", () => {
    const file = photoInput.files[0];
    photoInput.setCustomValidity("");
    photoError.textContent = "";
    photoPreview.hidden = true;
    if (previewUrl) URL.revokeObjectURL(previewUrl);
    previewUrl = undefined;

    if (!file) return;

    const extension = file.name.split(".").pop().toLowerCase();
    const maxBytes = Number(photoInput.dataset.maxBytes);
    if (!allowedExtensions.has(extension)) {
      photoInput.setCustomValidity("Choose a JPG, JPEG, PNG, or WEBP image.");
      photoError.textContent = photoInput.validationMessage;
      return;
    }
    if (file.size > maxBytes) {
      photoInput.setCustomValidity("The image must be 5 MB or smaller.");
      photoError.textContent = photoInput.validationMessage;
      return;
    }

    previewUrl = URL.createObjectURL(file);
    photoPreviewImage.src = previewUrl;
    photoPreviewName.textContent = file.name;
    photoPreview.hidden = false;
  });

  document.querySelector("#remove-photo").addEventListener("click", () => {
    photoInput.value = "";
    photoInput.setCustomValidity("");
    photoError.textContent = "";
    photoPreview.hidden = true;
    if (previewUrl) URL.revokeObjectURL(previewUrl);
    previewUrl = undefined;
  });
}

const mapElement = document.querySelector("#report-map");
if (mapElement) {
  const latitudeInput = document.querySelector("#report-latitude");
  const longitudeInput = document.querySelector("#report-longitude");
  const clearLocationButton = document.querySelector("#clear-map-location");
  const mapFallback = document.querySelector("#map-fallback");

  if (window.L) {
    const map = L.map(mapElement).setView([20, 0], 2);
    L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
      maxZoom: 19,
      attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
    }).addTo(map);

    let marker;
    const updateMapMarker = (latitude, longitude) => {
      const location = [latitude, longitude];
      if (marker) marker.setLatLng(location);
      else marker = L.marker(location).addTo(map);
    };

    const hasCoordinates = () =>
      latitudeInput.value !== "" && longitudeInput.value !== "";

    if (hasCoordinates()) {
      const latitude = Number(latitudeInput.value);
      const longitude = Number(longitudeInput.value);
      if (Number.isFinite(latitude) && Number.isFinite(longitude)) {
        updateMapMarker(latitude, longitude);
        map.setView([latitude, longitude], 15);
      }
    }

    map.on("click", (event) => {
      latitudeInput.value = event.latlng.lat.toFixed(6);
      longitudeInput.value = event.latlng.lng.toFixed(6);
      updateMapMarker(event.latlng.lat, event.latlng.lng);
    });

    [latitudeInput, longitudeInput].forEach((input) => {
      input.addEventListener("change", () => {
        if (!hasCoordinates()) return;
        const latitude = Number(latitudeInput.value);
        const longitude = Number(longitudeInput.value);
        if (
          Number.isFinite(latitude) &&
          Number.isFinite(longitude) &&
          Math.abs(latitude) <= 90 &&
          Math.abs(longitude) <= 180
        ) {
          updateMapMarker(latitude, longitude);
          map.setView([latitude, longitude], 15);
        }
      });
    });

    clearLocationButton.addEventListener("click", () => {
      latitudeInput.value = "";
      longitudeInput.value = "";
      if (marker) {
        map.removeLayer(marker);
        marker = undefined;
      }
    });
    window.setTimeout(() => map.invalidateSize(), 0);
  } else {
    mapElement.hidden = true;
    mapFallback.hidden = false;
    clearLocationButton.disabled = true;
  }
}
