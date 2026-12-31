/* The tools for statistics. A page carries this file only for a stranger who said "yes", see cms_core/reach.py.
   The names of the tools and the events come from the panel and the parts of the site. */
(() => {
  const { ga4, gtm, clarity: clarityId, events } = document.currentScript.dataset;
  const rules = JSON.parse(events).map(([name, pattern]) => [name, new RegExp(pattern)]);
  let running = false;

  const load = (address) => { const script = document.createElement("script"); script.async = true; script.src = address; document.head.append(script); };
  // Of the address only the path and the marks of a campaign are told.
  const clean = (address) => {
    if (!address) return "";
    const url = new URL(address), kept = new URLSearchParams([...url.searchParams].filter(([name]) => name.startsWith("utm_"))).toString();
    return url.origin + url.pathname + (kept && "?" + kept);
  };

  const start = () => {
    running = true;
    if (gtm || ga4) {
      window.dataLayer = window.dataLayer || [];
      window.gtag = function () { dataLayer.push(arguments); };
      gtag("consent", "default", { ad_storage: "denied", ad_user_data: "denied", ad_personalization: "denied", analytics_storage: "denied" });
      gtag("consent", "update", { analytics_storage: "granted" });
      gtag("set", { page_location: clean(location.href), page_referrer: clean(document.referrer), allow_google_signals: false, allow_ad_personalization_signals: false });
      if (gtm) {
        // Only templates of Google itself: no HTML, script or picture that somebody typed into the container.
        dataLayer.push({ "gtm.blocklist": ["customScripts", "nonGoogleScripts", "customPixels"] });
        dataLayer.push({ "gtm.start": Date.now(), event: "gtm.js" });
        load("https://www.googletagmanager.com/gtm.js?id=" + gtm);
      } else {
        gtag("js", new Date());
        gtag("config", ga4);
        load("https://www.googletagmanager.com/gtag/js?id=" + ga4);
      }
    }
    if (clarityId) {
      document.querySelectorAll("form, input, textarea, select").forEach((field) => field.setAttribute("data-clarity-mask", "true"));
      window.clarity = window.clarity || function () { (window.clarity.q = window.clarity.q || []).push(arguments); };
      clarity("consentv2", { ad_Storage: "denied", analytics_Storage: "granted" });
      load("https://www.clarity.ms/tag/" + clarityId);
    }
  };
  // After the page itself, so that it never waits for this.
  const later = () => {
    const go = () => ("requestIdleCallback" in window ? requestIdleCallback(start, { timeout: 4000 }) : setTimeout(start, 1500));
    document.readyState === "complete" ? go() : addEventListener("load", go);
  };

  // Events hold a name and where the link leads, nothing about the person.
  const tell = (address) => {
    if (!running) return;
    const url = new URL(address, location.href), own = url.origin === location.origin, where = own ? url.pathname + url.search : url.href;
    const name = rules.find(([, pattern]) => pattern.test(where))?.[0], link = own ? url.pathname : url.host || url.protocol;
    if (!name) return;
    if (gtm) dataLayer.push({ event: name, link });
    else if (ga4) gtag("event", name, { link });
    if (clarityId) clarity("event", name);
  };
  addEventListener("click", ({ target }) => { const link = target.closest?.("a[href]"); if (link) tell(link.href); }, true);
  addEventListener("submit", ({ target }) => tell(target.action), true);

  later();
})();
