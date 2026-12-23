import { useEffect, useState } from "react";
import { MotionConfig } from "framer-motion";
import { OverviewPage } from "./pages/OverviewPage";
import { ServicesPage } from "./pages/ServicesPage";

type AppRoute = "/" | "/services";

function normalizeRoute(pathname: string): AppRoute {
  return pathname.startsWith("/services") ? "/services" : "/";
}

export function App() {
  const [route, setRoute] = useState<AppRoute>(() =>
    typeof window !== "undefined" ? normalizeRoute(window.location.pathname) : "/",
  );

  useEffect(() => {
    const handlePopState = () => {
      setRoute(normalizeRoute(window.location.pathname));
    };
    window.addEventListener("popstate", handlePopState);
    return () => window.removeEventListener("popstate", handlePopState);
  }, []);

  const navigate = (href: string) => {
    const next = normalizeRoute(href);
    if (window.location.pathname !== next) {
      window.history.pushState(null, "", next);
    }
    setRoute(next);
    window.scrollTo(0, 0);
  };

  return (
    <MotionConfig reducedMotion="user">
      {route === "/services" ? (
        <ServicesPage onNavigate={navigate} />
      ) : (
        <OverviewPage onNavigate={navigate} />
      )}
    </MotionConfig>
  );
}

export default App;
