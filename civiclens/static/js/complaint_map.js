const complaintMapElement = document.querySelector("#complaint-map");

if (complaintMapElement) {
  const mapMessage = document.querySelector("#complaint-map-message");
  const mapForm = document.querySelector("#complaint-map-filters");
  const mapResults = document.querySelector("#complaint-map-results");
  const mapFallback = document.querySelector("#complaint-map-fallback");

  if (window.L) {
    const map = L.map(complaintMapElement, {
      zoomControl: true,
      scrollWheelZoom: true,
    }).setView([20, 0], 2);
    const markerLayer = L.layerGroup().addTo(map);
    let activeRequest;

    L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
      maxZoom: 19,
      attribution:
        '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
    }).addTo(map);

    const markerStyles = {
      submitted: "submitted",
      under_review: "under-review",
      verified: "verified",
      assigned: "assigned",
      accepted: "accepted",
      in_progress: "in-progress",
      awaiting_admin_verification: "awaiting-admin-verification",
      completed: "completed",
      resolved: "resolved",
      rejected: "rejected",
    };

    const createPopup = (complaint) => {
      const popup = document.createElement("div");
      popup.className = "complaint-map-popup";

      const id = document.createElement("strong");
      id.className = "complaint-map-popup-id";
      id.textContent = complaint.public_id;
      popup.append(id);

      const title = document.createElement("p");
      title.className = "complaint-map-popup-title";
      title.textContent = complaint.title;
      popup.append(title);

      const details = document.createElement("dl");
      [
        ["Category", complaint.category],
        ["Priority", complaint.priority],
        ["Status", complaint.status_label],
      ].forEach(([label, value]) => {
        const row = document.createElement("div");
        const term = document.createElement("dt");
        const description = document.createElement("dd");
        term.textContent = label;
        description.textContent = value;
        row.append(term, description);
        details.append(row);
      });
      popup.append(details);

      if (complaint.details_url) {
        const link = document.createElement("a");
        link.className = "complaint-map-popup-link";
        link.href = complaint.details_url;
        link.textContent = "Open complaint details";
        popup.append(link);
      }
      return popup;
    };

    const loadComplaints = async () => {
      activeRequest?.abort();
      const controller = new AbortController();
      activeRequest = controller;
      const parameters = new URLSearchParams();
      new FormData(mapForm).forEach((value, key) => {
        if (typeof value === "string" && value.trim()) {
          parameters.set(key, value.trim());
        }
      });

      mapMessage.textContent = "Loading complaint locations…";
      mapResults.textContent = "";
      try {
        const response = await fetch(
          `${complaintMapElement.dataset.endpoint}?${parameters.toString()}`,
          {
            credentials: "same-origin",
            headers: { Accept: "application/json" },
            signal: controller.signal,
          },
        );
        if (!response.headers.get("content-type")?.includes("application/json")) {
          throw new Error("Your session may have expired. Refresh and sign in again.");
        }
        const data = await response.json();
        if (!response.ok) {
          throw new Error(data.error || "Complaint locations could not be loaded.");
        }

        markerLayer.clearLayers();
        const locations = [];
        data.items.forEach((complaint) => {
          const style = markerStyles[complaint.status] || "default";
          const icon = L.divIcon({
            className: `complaint-map-marker marker-${style}`,
            html: "<span></span>",
            iconSize: [24, 24],
            iconAnchor: [12, 12],
          });
          const location = [complaint.latitude, complaint.longitude];
          L.marker(location, { icon })
            .bindPopup(createPopup(complaint), { maxWidth: 280 })
            .addTo(markerLayer);
          locations.push(location);
        });

        if (locations.length) {
          map.fitBounds(locations, {
            padding: [28, 28],
            maxZoom: 14,
          });
          mapMessage.textContent = "";
          mapResults.textContent = `${data.count} complaint ${
            data.count === 1 ? "location" : "locations"
          } shown`;
        } else {
          mapMessage.textContent =
            "No complaints with valid map coordinates match these filters.";
          mapResults.textContent = "0 locations shown";
        }
      } catch (error) {
        if (error.name === "AbortError") return;
        mapMessage.textContent = error.message;
        mapResults.textContent = "";
      } finally {
        if (activeRequest === controller) {
          activeRequest = undefined;
        }
      }
    };

    mapForm.addEventListener("submit", (event) => {
      event.preventDefault();
      loadComplaints();
    });
    mapForm.addEventListener("change", loadComplaints);
    document.querySelector("#clear-map-filters").addEventListener("click", () => {
      mapForm.reset();
      loadComplaints();
    });

    loadComplaints();
    window.setTimeout(() => map.invalidateSize(), 0);
  } else {
    complaintMapElement.hidden = true;
    mapFallback.hidden = false;
  }
}
