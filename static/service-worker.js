self.addEventListener("install", (event) => {
  event.waitUntil(self.skipWaiting());
});

self.addEventListener("activate", (event) => {
  event.waitUntil(self.clients.claim());
});

self.addEventListener("push", (event) => {
  let payload = {};
  if (event.data) {
    try {
      payload = event.data.json();
    } catch {
      payload = { body: event.data.text() };
    }
  }

  const title = typeof payload.title === "string" && payload.title
    ? payload.title
    : "WorkConnect";
  const options = {
    body: typeof payload.body === "string" ? payload.body : "",
    icon: "/static/images/workconnect-icon-192.png",
    badge: "/static/images/workconnect-icon-180.png",
    data: { url: payload.url || "/notifications" },
    tag: payload.tag || "workconnect-application-update",
    renotify: false,
  };

  event.waitUntil(self.registration.showNotification(title, options));
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const requestedUrl = event.notification.data && event.notification.data.url;
  let destination;
  try {
    destination = new URL(requestedUrl || "/notifications", self.location.origin);
  } catch {
    destination = new URL("/notifications", self.location.origin);
  }

  if (destination.origin !== self.location.origin) {
    return;
  }

  event.waitUntil(
    self.clients.matchAll({ type: "window", includeUncontrolled: true }).then(
      async (clients) => {
        const existingClient = clients.find((client) => {
          try {
            return new URL(client.url).origin === self.location.origin;
          } catch {
            return false;
          }
        });

        if (existingClient) {
          if (typeof existingClient.navigate === "function") {
            try {
              const navigatedClient = await existingClient.navigate(
                destination.href
              );
              if (navigatedClient) {
                return navigatedClient.focus();
              }
            } catch (error) {
              console.warn("Could not navigate the existing WorkConnect tab.", error);
            }
          }
        }

        return self.clients.openWindow(destination.href);
      }
    )
  );
});
