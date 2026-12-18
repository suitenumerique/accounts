import styles from "./styles.css?inline";
import tokens from "virtual:gaufre-tokens";
import brandSvg from "./numerique-gouv.svg?raw";
import { services } from "./config";
import { labelsFor } from "./labels";

const widgetName = "lagaufre";

type Service = {
  name: string;
  url: string;
  maturity?: string;
  logo?: string;
  accessibleName?: string;
};

type ServicesResponse = {
  services: Service[];
  error?: unknown;
};

type Placement = {
  top?: number;
  bottom?: number;
  left?: number;
  right?: number;
};

type GaufreWidgetArgs = Placement & {
  api?: string;
  data?: ServicesResponse;
  buttonElement?: HTMLElement | null;
  open?: boolean;
  locale?: string;
  theme?: string;
  label?: string;
  newWindowLabelSuffix?: string;
};

type WidgetCommand = [widgetName: string, event: string, args?: unknown];

declare global {
  interface Window {
    _lasuite_widget?: WidgetCommand[];
  }
}

const eventName = (name: string) => `lasuite-widget-${widgetName}-${name}`;

const triggerEvent = (name: string, detail?: unknown) => {
  document.dispatchEvent(new CustomEvent(eventName(name), { detail }));
};

const listenEvent = <T>(name: string, callback: (detail: T) => void) => {
  const handler = (event: Event) => callback((event as CustomEvent<T>).detail);
  document.addEventListener(eventName(name), handler);
  return () => document.removeEventListener(eventName(name), handler);
};

const logoFiles = import.meta.glob("./logos/*.svg", {
  query: "?raw",
  import: "default",
  eager: true,
});

const logoByName = Object.fromEntries(
  Object.entries(logoFiles).map(([file, svg]) => [file.slice("./logos/".length, -".svg".length), svg]),
);

// Logos from the local config are inlined so they follow the theme colors.
// Logos from an API response are loaded as images, with the URL kept out of HTML.
const logoElement = (service: Service) => {
  const trustedSvg = logoByName[service.logo!];
  if (typeof trustedSvg === "string") {
    const template = document.createElement("template");
    template.innerHTML = trustedSvg;
    return template.content.firstElementChild ?? document.createElement("span");
  }

  const image = document.createElement("img");
  image.className = "service-logo";
  image.alt = "";
  image.src = service.logo!;
  image.addEventListener("error", () => {
    image.style.display = "none";
  });
  return image;
};

const systemDark = window.matchMedia("(prefers-color-scheme: dark)");

// Pages built with Cunningham already define the theme variables: the widget
// uses them, so it follows the page theme.
const defaultTheme = () =>
  getComputedStyle(document.documentElement).getPropertyValue(
    "--c--contextuals--background--surface--primary",
  )
    ? "inherit"
    : "light";

const PANEL_WIDTH = 272;
const PANEL_MAX_HEIGHT = 272;
const PANEL_GAP = 10;

// Keeps the panel inside the viewport on the side it opened, so the list can scroll.
const panelMaxHeight = ({ top, bottom }: Placement) => {
  const room =
    typeof top === "number"
      ? window.innerHeight - top - (typeof bottom === "number" ? bottom : PANEL_GAP)
      : typeof bottom === "number"
        ? window.innerHeight - bottom - PANEL_GAP
        : PANEL_MAX_HEIGHT;
  return Math.round(Math.min(PANEL_MAX_HEIGHT, Math.max(room, 0)));
};

// Opens on the side of the button with the most room, aligned with the button.
const placeNextTo = (button: HTMLElement): Placement => {
  const rect = button.getBoundingClientRect();
  const placement: Placement = {};
  if (rect.top > window.innerHeight / 2) {
    placement.bottom = Math.round(window.innerHeight - rect.top + PANEL_GAP);
  } else {
    placement.top = Math.round(rect.bottom + PANEL_GAP);
  }
  if (rect.left + PANEL_WIDTH > window.innerWidth) {
    placement.right = Math.round(window.innerWidth - rect.right);
  } else {
    placement.left = Math.round(rect.left);
  }
  return placement;
};

let teardown: (() => void) | null = null;

// Initialize widget (load data and prepare shadow DOM). A new init replaces the previous widget.
listenEvent("init", async (args: GaufreWidgetArgs = {}) => {
  teardown?.();
  const cleanups: (() => void)[] = [];

  let isVisible = false;
  const labels = labelsFor(args.locale || document.documentElement.lang);
  const newWindowSuffix = args.newWindowLabelSuffix ?? labels.newWindowSuffix;
  const button = args.buttonElement;

  const htmlContent = `
    <style>${styles}</style>
    <div id="wrapper" role="dialog" aria-modal="true" tabindex="-1">
      <div id="content">
        <div id="loading" class="loading">Loading services...</div>
        <div id="services-container" class="services-container" style="display: none;"></div>
        <div id="error" class="error" style="display: none;"></div>
      </div>
      <div id="footer-brand">
        <a class="brand-link" href="https://numerique.gouv.fr/" target="_blank" rel="noopener noreferrer" aria-label="numerique.gouv.fr${newWindowSuffix}">
          ${brandSvg}
        </a>
      </div>
    </div>
  `;

  // Create shadow DOM widget
  const shadowContainer = document.createElement("div");
  shadowContainer.id = `lasuite-widget-${widgetName}-shadow`;
  const shadowRoot = shadowContainer.attachShadow({ mode: "open" });
  shadowRoot.innerHTML = htmlContent;
  const tokensStyle = document.createElement("style");
  shadowRoot.prepend(tokensStyle);

  const wrapper = shadowRoot.querySelector<HTMLDivElement>("#wrapper")!;
  const loadingDiv = shadowRoot.querySelector<HTMLDivElement>("#loading")!;
  const servicesContainer = shadowRoot.querySelector<HTMLDivElement>("#services-container")!;
  const errorDiv = shadowRoot.querySelector<HTMLDivElement>("#error")!;

  // Theme: "light", "dark", "auto", any Cunningham theme name, or "inherit" to use
  // the Cunningham variables of the page. Defaults to "inherit" on Cunningham pages.
  let theme = args.theme || defaultTheme();
  const applyTheme = () => {
    tokensStyle.textContent = theme === "inherit" ? "" : tokens;
    const resolved = theme === "auto" ? (systemDark.matches ? "dark" : "light") : theme;
    if (resolved === "light" || resolved === "default" || resolved === "inherit") {
      shadowContainer.removeAttribute("data-theme");
    } else {
      shadowContainer.setAttribute("data-theme", resolved);
    }
  };
  applyTheme();
  const onSystemThemeChange = () => {
    if (theme === "auto") applyTheme();
  };
  systemDark.addEventListener("change", onSystemThemeChange);
  cleanups.push(() => systemDark.removeEventListener("change", onSystemThemeChange));
  cleanups.push(
    listenEvent("theme", (value: string) => {
      theme = value || defaultTheme();
      applyTheme();
    }),
  );

  // Positioning, computed each time the panel opens: fixed values,
  // next to the button, or top right of the page
  const place = () => {
    const fixed: Placement = { top: args.top, bottom: args.bottom, left: args.left, right: args.right };
    const hasFixed = Object.values(fixed).some((value) => value !== undefined);
    const { top, bottom, left, right } = hasFixed
      ? fixed
      : button
        ? placeNextTo(button)
        : { top: 60, right: 60 };

    wrapper.style.top = typeof top === "number" ? `${top}px` : "unset";
    wrapper.style.bottom = typeof bottom === "number" ? `${bottom}px` : "unset";
    wrapper.style.left = typeof left === "number" ? `${left}px` : "unset";
    wrapper.style.right = typeof right === "number" ? `${right}px` : "unset";
    wrapper.style.maxHeight = `${panelMaxHeight({ top, bottom })}px`;
  };

  wrapper.setAttribute("aria-label", args.label || labels.title);

  // Initially hide the widget
  wrapper.style.display = "none";

  const showError = (message: string) => {
    loadingDiv.style.display = "none";
    servicesContainer.style.display = "none";
    errorDiv.style.display = "block";
    errorDiv.textContent = message;
  };

  const renderServices = (data: ServicesResponse) => {
    loadingDiv.style.display = "none";
    errorDiv.style.display = "none";
    servicesContainer.style.display = "block";

    servicesContainer.replaceChildren();

    // Create services grid
    const servicesGrid = document.createElement("ul");
    servicesGrid.className = "services-grid";

    data.services.forEach((service) => {
      if (!service.logo) return;

      const serviceCard = document.createElement("li");
      serviceCard.className = "service-card";

      const link = document.createElement("a");
      link.href = service.url;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      link.setAttribute("aria-label", `${service.accessibleName ?? service.name}${newWindowSuffix}`);
      link.append(logoElement(service));

      if (service.maturity && service.maturity !== "stable") {
        const badge = document.createElement("div");
        badge.className = "maturity-badge";
        badge.textContent = service.maturity;
        link.append(badge);
      }

      const info = document.createElement("div");
      info.className = "service-info";
      const name = document.createElement("div");
      name.className = "service-name";
      name.textContent = service.name;
      info.append(name);
      link.append(info);

      serviceCard.append(link);
      servicesGrid.appendChild(serviceCard);
    });

    servicesContainer.appendChild(servicesGrid);
  };

  const handleClickOutside = (event: MouseEvent) => {
    if (!shadowContainer.contains(event.target as Node)) {
      triggerEvent("close");
    }
  };

  // Keep Tab inside the panel and close it with Escape
  const handleKeydown = (event: KeyboardEvent) => {
    if (event.key === "Escape") {
      event.preventDefault();
      triggerEvent("close");
      return;
    }
    if (event.key !== "Tab") return;

    const focusable = Array.from(wrapper.querySelectorAll<HTMLElement>("a,button")).filter(
      (element) => element.offsetWidth > 0 && element.offsetHeight > 0,
    );
    if (focusable.length === 0) return;

    const first = focusable[0];
    const last = focusable[focusable.length - 1];
    const active = shadowRoot.activeElement;

    if (event.shiftKey && (active === first || active === wrapper)) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && active === last) {
      event.preventDefault();
      first.focus();
    }
  };

  let openTimeout: number | undefined;

  const stopListening = () => {
    window.clearTimeout(openTimeout);
    document.removeEventListener("click", handleClickOutside);
    document.removeEventListener("keydown", handleKeydown);
  };

  // Open widget (show the prepared shadow DOM)
  cleanups.push(
    listenEvent("open", () => {
      place();
      wrapper.style.display = "flex";
      isVisible = true;
      button?.setAttribute("aria-expanded", "true");
      document.addEventListener("keydown", handleKeydown);
      wrapper.focus();

      // Delay only the outside click, so Escape can close the panel during the first 200 ms.
      openTimeout = window.setTimeout(() => {
        document.addEventListener("click", handleClickOutside);
      }, 200);

      triggerEvent("opened");
    }),
  );

  // Close widget (hide the shadow DOM)
  cleanups.push(
    listenEvent("close", () => {
      stopListening();

      if (!isVisible) {
        return; // Already closed
      }

      // Give focus back to the button, unless the user clicked somewhere else on the page
      const hadFocus = shadowRoot.activeElement !== null;
      wrapper.style.display = "none";
      isVisible = false;
      button?.setAttribute("aria-expanded", "false");
      if (hadFocus) button?.focus();

      triggerEvent("closed");
    }),
  );

  // Toggle widget visibility
  cleanups.push(
    listenEvent("toggle", () => {
      triggerEvent(isVisible ? "close" : "open");
    }),
  );

  if (button) {
    const onButtonClick = () => triggerEvent("toggle");
    button.setAttribute("aria-haspopup", "dialog");
    button.setAttribute("aria-expanded", "false");
    button.addEventListener("click", onButtonClick);
    cleanups.push(() => button.removeEventListener("click", onButtonClick));
  }

  teardown = () => {
    stopListening();
    cleanups.forEach((cleanup) => cleanup());
    shadowContainer.remove();
  };

  // Add to DOM but keep hidden
  document.body.appendChild(shadowContainer);

  // Load data: explicit data, then the API, then the local services config
  if (args.data) {
    renderServices(args.data);
  } else if (!args.api) {
    renderServices({ services });
  } else {
    // Fetch services from API
    try {
      const response = await fetch(args.api, {
        method: "GET",
      });

      const data = (await response.json()) as ServicesResponse;

      if (data.error) {
        showError(`Error: ${JSON.stringify(data.error)}`);
      } else if (data.services && data.services.length > 0) {
        renderServices(data);
      } else {
        showError("No services found");
      }
    } catch (error) {
      showError(`Failed to load services: ${error instanceof Error ? error.message : "Unknown error"}`);
    }
  }

  triggerEvent("initialized");

  if (args.open) {
    triggerEvent("open");
  }
});

// Pages queue commands in window._lasuite_widget before the script loads:
// replay the ones for this widget, then dispatch later pushes immediately.
// Commands for other widgets keep going through the previous push.
const queue = (window._lasuite_widget ??= []);
const previousPush = queue.push.bind(queue);
const pending = queue.filter(([name]) => name === widgetName);
const others = queue.filter(([name]) => name !== widgetName);
queue.length = 0;
previousPush(...others);
queue.push = (...commands: WidgetCommand[]) => {
  const forwarded: WidgetCommand[] = [];
  for (const command of commands) {
    const [name, event, args] = command;
    if (name === widgetName) triggerEvent(event, args);
    else forwarded.push(command);
  }
  return forwarded.length > 0 ? previousPush(...forwarded) : queue.length;
};
for (const [, event, args] of pending) {
  triggerEvent(event, args);
}
