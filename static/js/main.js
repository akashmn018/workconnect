const workerPhotoField = document.querySelector("[data-worker-photo-field]");
const accountTypeSelect = document.querySelector("#account-type");

document.querySelectorAll("[data-phone-verification-form]").forEach((form) => {
  form.addEventListener("submit", () => {
    const submitButton = form.querySelector("[data-phone-verification-submit]");
    const loadingStatus = form.querySelector("[data-phone-verification-loading]");
    if (!submitButton || !loadingStatus) {
      return;
    }

    submitButton.disabled = true;
    form.setAttribute("aria-busy", "true");
    loadingStatus.hidden = false;
    loadingStatus.textContent = form.dataset.phoneVerificationForm === "send"
      ? "Sending verification code..."
      : "Verifying phone number...";
  });
});

if (workerPhotoField && accountTypeSelect) {
  const photoInput = workerPhotoField.querySelector("[data-profile-photo-input]");
  const feedback = workerPhotoField.querySelector("[data-profile-photo-feedback]");

  const updateWorkerPhotoField = () => {
    const isWorker = accountTypeSelect.value === "worker";
    workerPhotoField.hidden = !isWorker;
    photoInput.disabled = !isWorker;
    if (!isWorker) {
      photoInput.value = "";
      photoInput.dispatchEvent(new Event("change"));
      feedback.textContent = "";
    }
  };

  accountTypeSelect.addEventListener("change", updateWorkerPhotoField);
  updateWorkerPhotoField();
}

document.querySelectorAll("[data-profile-photo-input]").forEach((input) => {
  const field = input.closest(".profile-photo-field");
  const preview = field.querySelector("[data-profile-photo-preview]");
  const fallback = field.querySelector("[data-profile-avatar-fallback]");
  const feedback = field.querySelector("[data-profile-photo-feedback]");
  const originalSrc = preview.getAttribute("src");
  const originallyHidden = preview.hidden;
  const fallbackOriginallyHidden = fallback.hidden;
  let previewUrl = null;

  const restorePreview = () => {
    if (previewUrl) {
      URL.revokeObjectURL(previewUrl);
      previewUrl = null;
    }
    if (originalSrc) {
      preview.src = originalSrc;
    } else {
      preview.removeAttribute("src");
    }
    preview.hidden = originallyHidden;
    fallback.hidden = fallbackOriginallyHidden;
  };

  preview.addEventListener("error", () => {
    if (previewUrl && preview.src === previewUrl) {
      input.value = "";
      feedback.textContent = "The selected file could not be previewed as an image.";
      restorePreview();
      return;
    }
    preview.hidden = true;
    fallback.hidden = false;
  });

  input.addEventListener("change", () => {
    feedback.textContent = "";
    const file = input.files && input.files[0];
    if (!file) {
      restorePreview();
      return;
    }

    const extension = file.name.split(".").pop().toLowerCase();
    if (!["jpg", "jpeg", "png", "webp"].includes(extension)) {
      input.value = "";
      feedback.textContent = "Choose a JPG, JPEG, PNG, or WEBP image.";
      restorePreview();
      return;
    }
    if (file.size > 5 * 1024 * 1024) {
      input.value = "";
      feedback.textContent = "Profile photos must be 5 MB or smaller.";
      restorePreview();
      return;
    }

    if (previewUrl) {
      URL.revokeObjectURL(previewUrl);
    }
    previewUrl = URL.createObjectURL(file);
    preview.src = previewUrl;
    preview.hidden = false;
    fallback.hidden = true;
  });
});

document.querySelectorAll("[data-profile-avatar] [data-profile-photo]").forEach((photo) => {
  photo.addEventListener("error", () => {
    photo.hidden = true;
    const fallback = photo.parentElement.querySelector("[data-profile-avatar-fallback]");
    if (fallback) {
      fallback.hidden = false;
    }
  });
});

document.querySelectorAll(
  "[data-open-profile-editor]:not([data-open-profile-photo])"
).forEach((link) => {
  link.addEventListener("click", (event) => {
    const editor = document.querySelector("#edit-profile");
    if (!editor) {
      return;
    }
    event.preventDefault();
    editor.open = true;
    editor.scrollIntoView({ behavior: "smooth", block: "start" });
    const focusTarget = link.hasAttribute("data-open-profile-photo")
      ? editor.querySelector("#profile-photo-input")
      : editor.querySelector("summary");
    if (focusTarget) {
      window.setTimeout(() => focusTarget.focus(), 250);
    }
  });
});

document.querySelectorAll("[data-open-profile-photo]").forEach((link) => {
  link.addEventListener("click", (event) => {
    const editor = document.querySelector("#edit-profile");
    if (!editor) {
      return;
    }
    event.preventDefault();
    editor.open = true;
    editor.scrollIntoView({ behavior: "smooth", block: "start" });
    const photoInput = editor.querySelector("#profile-photo-input");
    if (photoInput) {
      photoInput.focus({ preventScroll: true });
      photoInput.click();
    }
  });
});

const statCounters = document.querySelectorAll("[data-stat-counter]");

if (statCounters.length) {
  const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const formatCount = (value) => new Intl.NumberFormat().format(value);

  const animateCounter = (counter) => {
    if (counter.dataset.animated === "true") {
      return;
    }

    const target = Number(counter.dataset.statCounter);
    if (!Number.isSafeInteger(target) || target < 0) {
      return;
    }

    counter.dataset.animated = "true";
    if (reducedMotion) {
      counter.textContent = formatCount(target);
      return;
    }
    counter.classList.add("is-counted");

    const duration = 1100;
    const start = performance.now();
    const update = (now) => {
      const progress = Math.min((now - start) / duration, 1);
      const easedProgress = 1 - (1 - progress) ** 3;
      counter.textContent = formatCount(Math.round(target * easedProgress));
      if (progress < 1) {
        window.requestAnimationFrame(update);
      }
    };

    window.requestAnimationFrame(update);
  };

  if ("IntersectionObserver" in window) {
    const counterObserver = new IntersectionObserver((entries, observer) => {
      entries.forEach((entry) => {
        if (entry.isIntersecting) {
          animateCounter(entry.target);
          observer.unobserve(entry.target);
        }
      });
    }, { threshold: 0.35 });

    statCounters.forEach((counter) => counterObserver.observe(counter));
  } else {
    statCounters.forEach(animateCounter);
  }
}

const menuToggle = document.querySelector(".menu-toggle");
const siteNav = document.querySelector("#site-nav");

if (menuToggle && siteNav) {
  document.body.classList.add("nav-enhanced");

  const closeMenu = (returnFocus) => {
    menuToggle.setAttribute("aria-expanded", "false");
    menuToggle.setAttribute("aria-label", "Open navigation menu");
    siteNav.classList.remove("is-open");
    if (returnFocus) {
      menuToggle.focus();
    }
  };

  menuToggle.addEventListener("click", () => {
    const isExpanded = menuToggle.getAttribute("aria-expanded") === "true";
    menuToggle.setAttribute("aria-expanded", String(!isExpanded));
    menuToggle.setAttribute("aria-label", isExpanded ? "Open navigation menu" : "Close navigation menu");
    siteNav.classList.toggle("is-open", !isExpanded);
  });

  siteNav.addEventListener("click", (event) => {
    if (event.target instanceof Element && event.target.closest("a")) {
      closeMenu(false);
    }
  });

  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && menuToggle.getAttribute("aria-expanded") === "true") {
      closeMenu(true);
    }
  });

  document.addEventListener("click", (event) => {
    if (
      menuToggle.getAttribute("aria-expanded") === "true" &&
      event.target instanceof Node &&
      !menuToggle.contains(event.target) &&
      !siteNav.contains(event.target)
    ) {
      closeMenu(false);
    }
  });

  window.addEventListener("resize", () => {
    if (window.innerWidth > 720 && menuToggle.getAttribute("aria-expanded") === "true") {
      closeMenu(false);
    }
  });
}

const chatRoom = document.querySelector("[data-chat-room]");

if (chatRoom) {
  const messagesElement = chatRoom.querySelector("[data-chat-messages]");
  const chatForm = chatRoom.querySelector("[data-chat-form]");
  const feedback = chatRoom.querySelector("[data-chat-feedback]");
  const messageInput = chatForm.elements.namedItem("body");
  const csrfToken = chatForm.elements.namedItem("csrf_token").value;
  const messageIds = new Set();
  const currentUserId = chatRoom.dataset.currentUserId;
  let latestMessageId = "0";
  let polling = false;
  const compareMessageIds = (left, right) => {
    if (left.length !== right.length) {
      return left.length - right.length;
    }
    return left.localeCompare(right);
  };

  const displayMessage = (message) => {
    const messageId = String(message.id);
    if (messageIds.has(messageId)) {
      return;
    }

    messageIds.add(messageId);
    if (compareMessageIds(messageId, latestMessageId) > 0) {
      latestMessageId = messageId;
    }
    const shouldStickToLatest =
      messagesElement.scrollHeight -
        messagesElement.scrollTop -
        messagesElement.clientHeight <
      80;
    const isOwnMessage = String(message.sender_id) === currentUserId;
    const article = document.createElement("article");
    article.className = isOwnMessage ? "chat-message chat-message-own" : "chat-message";
    article.dataset.messageId = messageId;

    const sender = document.createElement("span");
    sender.className = "chat-message-sender";
    sender.textContent = isOwnMessage ? "You" : chatRoom.dataset.chatPartner;

    const body = document.createElement("p");
    body.className = "chat-message-body";
    body.textContent = message.body;

    const timestamp = document.createElement("time");
    timestamp.textContent = message.created_at;

    article.append(sender, body, timestamp);
    const emptyState = messagesElement.querySelector("[data-chat-empty]");
    if (emptyState) {
      emptyState.remove();
    }
    const laterMessage = Array.from(messagesElement.children).find((child) =>
      child.dataset.messageId &&
      compareMessageIds(child.dataset.messageId, messageId) > 0
    );
    if (laterMessage) {
      messagesElement.insertBefore(article, laterMessage);
    } else {
      messagesElement.append(article);
    }
    if (shouldStickToLatest) {
      messagesElement.scrollTop = messagesElement.scrollHeight;
    }
  };

  const pollMessages = async () => {
    if (polling) {
      return;
    }
    polling = true;
    try {
      const url = new URL(chatRoom.dataset.messagesUrl, window.location.origin);
      url.searchParams.set("after_id", latestMessageId);
      const response = await fetch(url, {
        headers: { Accept: "application/json" },
        cache: "no-store",
      });
      if (!response.ok) {
        throw new Error("Chat messages could not be refreshed.");
      }
      const result = await response.json();
      result.messages.forEach(displayMessage);
      feedback.textContent = "";
    } catch (_error) {
      feedback.textContent = "Connection interrupted. Retrying shortly.";
    } finally {
      polling = false;
      window.setTimeout(pollMessages, 3000);
    }
  };

  chatForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    const body = messageInput.value.trim();
    if (!body) {
      feedback.textContent = "Enter a message before sending.";
      return;
    }

    const submitButton = chatForm.querySelector('button[type="submit"]');
    submitButton.disabled = true;
    feedback.textContent = "Sending…";
    const formData = new URLSearchParams();
    formData.set("csrf_token", csrfToken);
    formData.set("body", body);

    try {
      const response = await fetch(chatRoom.dataset.messagesUrl, {
        method: "POST",
        headers: {
          Accept: "application/json",
          "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8",
        },
        body: formData,
      });
      const result = await response.json();
      if (!response.ok) {
        throw new Error(result.error || "Message could not be sent.");
      }
      displayMessage(result.message);
      messageInput.value = "";
      feedback.textContent = "";
    } catch (error) {
      feedback.textContent = error.message || "Message could not be sent.";
    } finally {
      submitButton.disabled = false;
      messageInput.focus();
    }
  });

  messageInput.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      chatForm.requestSubmit();
    }
  });

  pollMessages();
}

const unreadCountLinks = document.querySelectorAll("[data-unread-count-url]");

if (unreadCountLinks.length) {
  const refreshUnreadCounts = async () => {
    await Promise.all(
      Array.from(unreadCountLinks, async (link) => {
        const badge = link.querySelector("[data-unread-count]");
        try {
          const response = await fetch(link.dataset.unreadCountUrl, {
            headers: { Accept: "application/json" },
            cache: "no-store",
          });
          if (!response.ok) {
            return;
          }
          const result = await response.json();
          badge.textContent = result.unread_count
            ? `${result.unread_count} unread`
            : "";
          badge.hidden = result.unread_count === 0;
        } catch (_error) {
          // Keep the last server-rendered count while offline.
        }
      })
    );
  };

  refreshUnreadCounts();
  window.setInterval(refreshUnreadCounts, 15000);
}

const employerContactCards = document.querySelectorAll("[data-employer-contact-url]");

if (employerContactCards.length) {
  employerContactCards.forEach(async (card) => {
    const status = card.querySelector("[data-contact-status]");
    const verifiedPhone = card.querySelector("[data-verified-phone]");
    const phoneLink = card.querySelector("[data-phone-link]");
    const callLink = card.querySelector("[data-call-employer]");

    try {
      const response = await fetch(card.dataset.employerContactUrl, {
        headers: { Accept: "application/json" },
        cache: "no-store",
      });
      if (!response.ok) {
        status.textContent = "Verified contact details are unavailable.";
        return;
      }

      const contact = await response.json();
      if (
        !contact.verified ||
        typeof contact.phone_number !== "string" ||
        !/^\+[1-9]\d{7,14}$/.test(contact.phone_number)
      ) {
        status.textContent = "The employer has no verified phone number yet.";
        return;
      }

      phoneLink.href = `tel:${contact.phone_number}`;
      phoneLink.textContent = contact.phone_number;
      verifiedPhone.hidden = false;
      callLink.href = `tel:${contact.phone_number}`;
      callLink.hidden = false;
      status.textContent = "";
    } catch (_error) {
      status.textContent = "Verified contact details could not be loaded.";
    }
  });
}

const hiredJobLocationCards = document.querySelectorAll("[data-job-location-url]");

if (hiredJobLocationCards.length) {
  hiredJobLocationCards.forEach(async (card) => {
    const status = card.querySelector("[data-job-location-status]");
    const navigationLink = card.querySelector("[data-google-navigation]");
    try {
      const response = await fetch(card.dataset.jobLocationUrl, {
        headers: { Accept: "application/json" },
        cache: "no-store",
      });
      if (!response.ok) {
        status.textContent = "Shared work location is unavailable.";
        return;
      }

      const location = await response.json();
      if (!location.available) {
        status.textContent = "The employer has not shared an exact work location.";
        return;
      }

      const destination =
        location.latitude !== null && location.longitude !== null
          ? `${location.latitude},${location.longitude}`
          : location.work_address;
      if (!destination) {
        status.textContent = "The employer has not shared an exact work location.";
        return;
      }

      navigationLink.href =
        `https://www.google.com/maps/dir/?api=1&destination=${encodeURIComponent(destination)}` +
        "&travelmode=driving";
      navigationLink.target = "_blank";
      navigationLink.rel = "noopener noreferrer";
      navigationLink.hidden = false;
      status.textContent = "";
    } catch (_error) {
      status.textContent = "Shared work location could not be loaded.";
    }
  });
}

const jobMapImage = document.querySelector("[data-job-map]");

if (jobMapImage) {
  const showMapFallback = () => {
    jobMapImage.hidden = true;
    const feedback = document.querySelector("[data-map-feedback]");
    if (feedback) {
      feedback.hidden = false;
    }
  };
  jobMapImage.addEventListener("error", showMapFallback);
  if (jobMapImage.complete && jobMapImage.naturalWidth === 0) {
    showMapFallback();
  }
}

const routeEstimateForm = document.querySelector("[data-route-estimate]");

if (routeEstimateForm) {
  routeEstimateForm.addEventListener("submit", (event) => {
    event.preventDefault();
    const feedback = routeEstimateForm.querySelector("[data-estimate-feedback]");
    const submitButton = routeEstimateForm.querySelector('button[type="submit"]');

    if (!window.isSecureContext && window.location.hostname !== "localhost") {
      feedback.textContent = "Location permission requires a secure HTTPS connection.";
      return;
    }
    if (!navigator.geolocation) {
      feedback.textContent = "This browser does not support device location.";
      return;
    }

    submitButton.disabled = true;
    feedback.textContent = "Requesting device location…";
    navigator.geolocation.getCurrentPosition(
      async (position) => {
        feedback.textContent = "Calculating distance and travel time…";
        const requestBody = new URLSearchParams(new FormData(routeEstimateForm));
        requestBody.set("origin_latitude", String(position.coords.latitude));
        requestBody.set("origin_longitude", String(position.coords.longitude));
        try {
          const response = await fetch(routeEstimateForm.dataset.estimateUrl, {
            method: "POST",
            headers: {
              Accept: "application/json",
              "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8",
            },
            body: requestBody,
            cache: "no-store",
          });
          const result = await response.json();
          if (!response.ok) {
            throw new Error(result.error || "Travel estimate is unavailable.");
          }

          feedback.textContent =
            `${result.distance} · estimated drive ${result.travel_time}. ` +
            "Your device location was not saved by WorkConnect.";
        } catch (error) {
          feedback.textContent =
            error.message || "Travel estimate could not be loaded.";
        } finally {
          submitButton.disabled = false;
        }
      },
      (error) => {
        if (error.code === 1) {
          feedback.textContent = "Location permission was denied. Allow access to estimate travel.";
        } else if (error.code === 2) {
          feedback.textContent = "Your current location could not be determined.";
        } else if (error.code === 3) {
          feedback.textContent = "Location request timed out. Please try again.";
        } else {
          feedback.textContent = "Device location is unavailable.";
        }
        submitButton.disabled = false;
      },
      { enableHighAccuracy: false, maximumAge: 60000, timeout: 10000 }
    );
  });
}

const workTransitionForms = document.querySelectorAll(
  "[data-work-transition-form]"
);

workTransitionForms.forEach((form) => {
  form.addEventListener("submit", () => {
    const submitButton = form.querySelector('button[type="submit"]');
    const status = form.querySelector("[data-transition-status]");
    if (!submitButton || submitButton.disabled) {
      return;
    }

    submitButton.disabled = true;
    submitButton.textContent = form.dataset.loadingLabel || "Please wait…";
    form.setAttribute("aria-busy", "true");
    if (status) {
      status.textContent = form.dataset.loadingMessage || "Please wait…";
    }
  });
});

const arrivalVerificationForms = document.querySelectorAll(
  "[data-arrival-verification-form]"
);

arrivalVerificationForms.forEach((form) => {
  const scanButton = form.querySelector("[data-arrival-scan]");
  const video = form.querySelector("[data-arrival-video]");
  const codeInput = form.querySelector('input[name="code"]');
  const status = form.querySelector("[data-arrival-scan-status]");
  let stream = null;
  let scanning = false;

  const stopScanner = () => {
    scanning = false;
    if (stream) {
      stream.getTracks().forEach((track) => track.stop());
      stream = null;
    }
    video.srcObject = null;
    video.hidden = true;
    scanButton.textContent = "Scan QR";
  };

  window.addEventListener("pagehide", stopScanner, { once: true });

  scanButton.addEventListener("click", async () => {
    if (scanning) {
      stopScanner();
      status.textContent = "QR scanning stopped. You can enter the code manually.";
      return;
    }
    if (typeof window.BarcodeDetector !== "function") {
      status.textContent =
        "QR scanning is not supported by this browser. Enter the worker's 8-digit code.";
      return;
    }
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      status.textContent =
        "Camera access is unavailable. Enter the worker's 8-digit code.";
      return;
    }

    try {
      const detector = new window.BarcodeDetector({ formats: ["qr_code"] });
      stream = await navigator.mediaDevices.getUserMedia({
        audio: false,
        video: { facingMode: "environment" },
      });
      video.srcObject = stream;
      video.hidden = false;
      await video.play();
      scanning = true;
      scanButton.textContent = "Stop scanning";
      status.textContent = "Point the camera at the worker's arrival QR code.";

      while (scanning) {
        const results = await detector.detect(video);
        const code = results.find((result) =>
          /^\d{8}$/.test(result.rawValue || "")
        );
        if (code) {
          codeInput.value = code.rawValue;
          status.textContent =
            "Code scanned. Confirm the worker and job, then submit verification.";
          stopScanner();
          codeInput.focus();
          return;
        }
        await new Promise((resolve) => window.setTimeout(resolve, 150));
      }
    } catch (error) {
      console.warn("Arrival QR scanning failed.", error);
      stopScanner();
      status.textContent =
        "Camera scanning failed. Check camera permission or enter the code manually.";
    }
  });

  form.addEventListener("submit", stopScanner);
});

const razorpayOrderForms = document.querySelectorAll(
  "[data-razorpay-order-form]"
);

razorpayOrderForms.forEach((form) => {
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const submitButton = form.querySelector('button[type="submit"]');
    const status = form.querySelector("[data-payment-action-status]");
    if (!submitButton || submitButton.disabled) {
      return;
    }

    submitButton.disabled = true;
    status.textContent = "Preparing secure Razorpay checkout…";
    try {
      const orderResponse = await fetch(form.action, {
        method: "POST",
        headers: {
          Accept: "application/json",
          "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8",
        },
        body: new URLSearchParams(new FormData(form)),
      });
      const order = await orderResponse.json();
      if (!orderResponse.ok) {
        throw new Error(order.error || "Online payment could not be prepared.");
      }
      if (typeof window.Razorpay !== "function") {
        throw new Error("Razorpay checkout did not load. No payment was made.");
      }

      const csrfToken = new FormData(form).get("csrf_token");
      const checkout = new window.Razorpay({
        key: order.key_id,
        order_id: order.order_id,
        amount: order.amount,
        currency: order.currency,
        name: order.name,
        description: order.description,
        handler: async (gatewayResponse) => {
          status.textContent = "Verifying payment with Razorpay…";
          const verificationData = new URLSearchParams({
            csrf_token: csrfToken,
            razorpay_order_id: gatewayResponse.razorpay_order_id || order.order_id,
            razorpay_payment_id: gatewayResponse.razorpay_payment_id || "",
            razorpay_signature: gatewayResponse.razorpay_signature || "",
          });
          try {
            const verificationResponse = await fetch(order.verify_url, {
              method: "POST",
              headers: {
                Accept: "application/json",
                "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8",
              },
              body: verificationData,
            });
            const verification = await verificationResponse.json();
            if (!verificationResponse.ok) {
              throw new Error(
                verification.error || "Payment could not be verified."
              );
            }
            if (verification.status === "completed") {
              status.textContent = verification.message;
              window.setTimeout(() => window.location.reload(), 800);
              return;
            }
            status.textContent =
              verification.message ||
              "Payment is not confirmed yet. It remains pending until Razorpay verifies capture.";
            submitButton.disabled = false;
          } catch (error) {
            status.textContent =
              error.message || "Payment verification could not be completed.";
            submitButton.disabled = false;
          }
        },
        modal: {
          ondismiss: () => {
            status.textContent =
              "Checkout closed. No payment was marked complete.";
            submitButton.disabled = false;
          },
        },
      });
      checkout.on("payment.failed", () => {
        status.textContent =
          "Razorpay did not confirm this payment. It remains pending.";
        submitButton.disabled = false;
      });
      checkout.open();
    } catch (error) {
      status.textContent =
        error.message || "Online payment could not be started.";
      submitButton.disabled = false;
    }
  });
});

const notificationBell = document.querySelector("[data-notification-bell]");

if (notificationBell) {
  const notificationCount = notificationBell.querySelector(
    "[data-notification-count]"
  );
  const updateNotificationCount = async () => {
    try {
      const response = await fetch(notificationBell.dataset.countUrl, {
        headers: { Accept: "application/json" },
        credentials: "same-origin",
        cache: "no-store",
      });
      const result = await response.json();
      if (!response.ok || !Number.isSafeInteger(result.unread_count)) {
        throw new Error(result.error || "Notification count is unavailable.");
      }

      const unreadCount = Math.max(0, result.unread_count);
      notificationCount.textContent = unreadCount > 99
        ? "99+"
        : String(unreadCount);
      notificationCount.hidden = unreadCount === 0;
      notificationBell.setAttribute(
        "aria-label",
        unreadCount
          ? `Notifications, ${unreadCount} unread`
          : "Notifications"
      );
      notificationBell.dataset.state = "ready";
    } catch (error) {
      notificationBell.dataset.state = "error";
      notificationBell.setAttribute(
        "aria-label",
        "Notifications, unread count unavailable"
      );
      console.error("Could not load the WorkConnect notification count.", error);
    }
  };

  updateNotificationCount();
  window.setInterval(updateNotificationCount, 60000);
  window.addEventListener("focus", updateNotificationCount);
}

const pushNotificationPanel = document.querySelector(
  "[data-push-notification-panel]"
);

if (pushNotificationPanel) {
  const status = pushNotificationPanel.querySelector(
    "[data-push-notification-status]"
  );
  const enableButton = pushNotificationPanel.querySelector("[data-enable-push]");
  const disableButton = pushNotificationPanel.querySelector("[data-disable-push]");
  let pushConfig = null;

  const setPushStatus = (message, state) => {
    status.textContent = message;
    status.dataset.state = state;
  };
  const showSubscribedState = (subscribed) => {
    enableButton.hidden = subscribed;
    disableButton.hidden = !subscribed;
  };
  const parseApiResponse = async (response, failureMessage) => {
    const text = await response.text();
    let result = {};
    if (text) {
      try {
        result = JSON.parse(text);
      } catch {
        throw new Error(failureMessage);
      }
    }
    if (!response.ok) {
      throw new Error(result.error || failureMessage);
    }
    return result;
  };
  const registerPushWorker = async () => {
    const registration = await navigator.serviceWorker.register(
      "/service-worker.js"
    );
    await navigator.serviceWorker.ready;
    return registration;
  };
  const savePushSubscription = async (subscription) => {
    const response = await fetch(pushNotificationPanel.dataset.subscribeUrl, {
      method: "POST",
      headers: {
        Accept: "application/json",
        "Content-Type": "application/json",
        "X-CSRF-Token": pushNotificationPanel.dataset.csrfToken,
      },
      credentials: "same-origin",
      body: JSON.stringify(subscription.toJSON()),
    });
    await parseApiResponse(response, "WorkConnect could not save this device.");
  };
  const isIosDevice = () =>
    /iPad|iPhone|iPod/.test(navigator.userAgent) ||
    (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
  const isInstalledApp = () =>
    window.matchMedia("(display-mode: standalone)").matches ||
    navigator.standalone === true;

  const initializePushPanel = async () => {
    const iosDevice = isIosDevice();
    if (
      iosDevice &&
      !isInstalledApp()
    ) {
      setPushStatus(
        "On iPhone or iPad, open WorkConnect in Safari, add it to your Home Screen, then enable notifications from the installed app.",
        "unsupported"
      );
      return;
    }
    if (
      !window.isSecureContext ||
      !("serviceWorker" in navigator) ||
      !("PushManager" in window) ||
      !("Notification" in window)
    ) {
      setPushStatus(
        "Browser push requires HTTPS and a browser with Web Push support. In-app notification history is still available.",
        "unsupported"
      );
      return;
    }

    try {
      const configResponse = await fetch(
        pushNotificationPanel.dataset.configUrl,
        {
          headers: { Accept: "application/json" },
          credentials: "same-origin",
          cache: "no-store",
        }
      );
      pushConfig = await parseApiResponse(
        configResponse,
        "Push notification configuration could not be checked."
      );
      if (!pushConfig.configured) {
        setPushStatus(
          pushConfig.error ||
            "Browser push is not configured on this server. In-app history remains available.",
          "unavailable"
        );
        return;
      }
      if (Notification.permission === "denied") {
        setPushStatus(
          "Notifications are blocked in this browser. Allow them in site settings to enable push.",
          "denied"
        );
        return;
      }

      enableButton.disabled = false;
      if (Notification.permission === "granted") {
        const registration = await registerPushWorker();
        const subscription = await registration.pushManager.getSubscription();
        if (subscription) {
          await savePushSubscription(subscription);
          showSubscribedState(true);
          setPushStatus("Notifications are enabled on this device.", "enabled");
          return;
        }
      }
      setPushStatus(
        "Choose Enable notifications to allow application updates on this device.",
        "ready"
      );
    } catch (error) {
      console.error("Could not initialize WorkConnect push notifications.", error);
      setPushStatus(
        error.message || "Push notification setup could not be checked.",
        "error"
      );
    }
  };

  const applicationServerKey = (key) => {
    const paddedKey = key.replace(/-/g, "+").replace(/_/g, "/");
    const rawKey = atob(paddedKey + "=".repeat((4 - paddedKey.length % 4) % 4));
    return Uint8Array.from(rawKey, (character) => character.charCodeAt(0));
  };

  enableButton.addEventListener("click", async () => {
    enableButton.disabled = true;
    try {
      if (!pushConfig || !pushConfig.configured) {
        throw new Error("Push notifications are not configured on this server.");
      }

      if (Notification.permission !== "granted") {
        const permission = await Notification.requestPermission();
        if (permission !== "granted") {
          if (permission === "denied") {
            setPushStatus(
              "Permission was denied. Allow notifications in browser site settings before trying again.",
              "denied"
            );
          } else {
            setPushStatus(
              "Permission was not granted. Choose Enable notifications to try again.",
              "ready"
            );
          }
          return;
        }
      }

      setPushStatus("Registering this device for notifications...", "loading");
      const registration = await registerPushWorker();
      let subscription = await registration.pushManager.getSubscription();
      if (!subscription) {
        subscription = await registration.pushManager.subscribe({
          userVisibleOnly: true,
          applicationServerKey: applicationServerKey(pushConfig.public_key),
        });
      }
      await savePushSubscription(subscription);
      showSubscribedState(true);
      setPushStatus("Notifications are enabled on this device.", "enabled");
    } catch (error) {
      console.error("Could not enable WorkConnect push notifications.", error);
      setPushStatus(
        error.message || "Push notifications could not be enabled. Please try again.",
        "error"
      );
    } finally {
      enableButton.disabled = false;
    }
  });

  disableButton.addEventListener("click", async () => {
    disableButton.disabled = true;
    try {
      const registration = await registerPushWorker();
      const subscription = await registration.pushManager.getSubscription();
      if (!subscription) {
        showSubscribedState(false);
        setPushStatus("This device is not subscribed to push notifications.", "ready");
        return;
      }

      const subscriptionInfo = subscription.toJSON();
      await subscription.unsubscribe();
      showSubscribedState(false);
      enableButton.disabled = false;
      const response = await fetch(
        pushNotificationPanel.dataset.unsubscribeUrl,
        {
          method: "POST",
          headers: {
            Accept: "application/json",
            "Content-Type": "application/json",
            "X-CSRF-Token": pushNotificationPanel.dataset.csrfToken,
          },
          credentials: "same-origin",
          body: JSON.stringify(subscriptionInfo),
        }
      );
      await parseApiResponse(
        response,
        "This device is unsubscribed, but WorkConnect could not remove its server record."
      );
      showSubscribedState(false);
      enableButton.disabled = false;
      setPushStatus("Notifications are turned off on this device.", "ready");
    } catch (error) {
      console.error("Could not disable WorkConnect push notifications.", error);
      setPushStatus(
        error.message || "Notifications could not be turned off on this device.",
        "error"
      );
    } finally {
      disableButton.disabled = false;
    }
  });

  initializePushPanel();
}
