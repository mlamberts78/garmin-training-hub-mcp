/* global L */
const routeSection = document.querySelector("[data-activity-route]");

if (routeSection && window.L) {
  const coordinates = JSON.parse(routeSection.dataset.activityRoute);
  const reference = coordinates[0][0][1];
  // Keep the entire route on the same side of Leaflet's world wrap.
  const segments = coordinates.map((segment) => segment.map(([lat, lon]) =>
    [lat, reference + ((lon - reference + 540) % 360 - 180)]));
  const bounds = L.latLngBounds(segments.flat());
  const preview = routeSection.querySelector(".route-preview");
  const dialog = routeSection.querySelector("dialog");
  const openButton = routeSection.querySelector("[data-route-open]");
  const fullMap = dialog.querySelector(".route-interactive");
  let interactive;

  function draw(map) {
    L.polyline(segments, { color: "#fff", weight: 8, interactive: false }).addTo(map);
    L.polyline(segments, { color: "#ce481c", weight: 4, interactive: false }).addTo(map);
    const start = segments[0][0];
    const finish = segments.at(-1).at(-1);
    L.circleMarker(start, {
      radius: 8, weight: 2, color: "#fff", fillColor: "#168a58", fillOpacity: 1, interactive: false,
    }).addTo(map);
    L.marker(finish, {
      icon: L.divIcon({ className: "route-finish", iconSize: [10, 10] }),
      interactive: false, keyboard: false,
    }).addTo(map);
  }

  function fit(map) {
    map.fitBounds(bounds, { padding: [24, 24], maxZoom: 16, animate: false });
  }

  function addBasemap(map) {
    map.attributionControl.setPrefix(false);
    L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
      attribution: '© <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
      maxZoom: 19,
      updateWhenIdle: true,
      referrerPolicy: "strict-origin-when-cross-origin",
    }).addTo(map);
  }

  routeSection.hidden = false;
  const previewMap = L.map(preview, {
    zoomControl: false, dragging: false, touchZoom: false,
    scrollWheelZoom: false, doubleClickZoom: false, boxZoom: false, keyboard: false, tapHold: false,
    zoomSnap: 0.25,
  });
  draw(previewMap);
  fit(previewMap);
  const visibility = new IntersectionObserver(([entry]) => {
    if (!entry.isIntersecting) return;
    visibility.disconnect();
    addBasemap(previewMap);
  });
  visibility.observe(preview);
  const observer = new ResizeObserver(() => {
    previewMap.invalidateSize({ pan: false });
    fit(previewMap);
    if (interactive) interactive.invalidateSize();
  });
  observer.observe(preview);
  observer.observe(fullMap);

  openButton.addEventListener("click", () => {
    dialog.showModal();
    interactive = L.map(fullMap, { zoomControl: false, maxZoom: 19, scrollWheelZoom: true });
    L.control.zoom({
      zoomInTitle: fullMap.dataset.zoomIn,
      zoomOutTitle: fullMap.dataset.zoomOut,
    }).addTo(interactive);
    draw(interactive);
    fit(interactive);
    addBasemap(interactive);
  });
  dialog.querySelector("[data-route-reset]").addEventListener("click", () => {
    if (interactive) fit(interactive);
  });
  dialog.addEventListener("close", () => {
    interactive?.remove();
    interactive = null;
    openButton.focus({ preventScroll: true });
  });
}
