/* PWA registration: static-shell service worker + one-click update toast.

   A new worker is never activated on its own: the user presses "Update"
   (a generation may be running, so no automatic reload). */

import { t } from "./i18n.js";
import { toast } from "./ui.js";

export function initPwa() {
  if (!("serviceWorker" in navigator)) return;
  let userAsked = false;
  let reloading = false;
  let shown = false;

  const offer = (worker) => {
    if (shown || !worker) return;
    shown = true;
    toast(t("pwa.update_ready"), "info", 15000, {
      label: t("pwa.update"),
      onClick: () => {
        userAsked = true;
        worker.postMessage({ type: "SKIP_WAITING" });
      },
    });
  };

  navigator.serviceWorker.addEventListener("controllerchange", () => {
    if (userAsked && !reloading) {
      reloading = true;
      window.location.reload();
    }
  });

  navigator.serviceWorker
    .register("/sw.js")
    .then((reg) => {
      const track = (sw) => {
        if (!sw) return;
        sw.addEventListener("statechange", () => {
          if (sw.state === "installed" && navigator.serviceWorker.controller) {
            offer(sw);
          }
        });
      };
      if (reg.waiting && navigator.serviceWorker.controller) offer(reg.waiting);
      if (reg.installing) track(reg.installing);
      reg.addEventListener("updatefound", () => track(reg.installing));
    })
    .catch(() => {
      /* insecure context or unsupported — app still works */
    });
}
