/** Light, dark or follow-the-device theme, remembered in this browser. */

import { useState, useEffect } from "react";

export type Theme = "light" | "dark" | "system";

/** The theme to draw: the device's preference when set to "system", otherwise the chosen one. */
function getResolvedTheme(theme: Theme): "light" | "dark" {
  if (theme === "system") {
    return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
  }
  return theme;
}

/**
 * Current theme and a setter. Applies it to the page, saves it in this browser, and follows
 * the device's setting live while on "system".
 */
export function useTheme() {
  const [theme, setTheme] = useState<Theme>(
    () => (localStorage.getItem("theme") as Theme) || "system"
  );

  useEffect(() => {
    document.documentElement.setAttribute("data-theme", getResolvedTheme(theme));
    localStorage.setItem("theme", theme);
  }, [theme]);

  // Listen for system theme changes when in "system" mode
  useEffect(() => {
    if (theme !== "system") return;
    const mq = window.matchMedia("(prefers-color-scheme: dark)");
    const handler = () => {
      document.documentElement.setAttribute("data-theme", getResolvedTheme("system"));
    };
    mq.addEventListener("change", handler);
    return () => mq.removeEventListener("change", handler);
  }, [theme]);

  const cycleTheme = () => {
    setTheme((prev) => {
      if (prev === "system") return "light";
      if (prev === "light") return "dark";
      return "system";
    });
  };

  return { theme, setTheme, cycleTheme };
}
