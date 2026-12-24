import { useEffect, useState } from "react";
import { MotionConfig } from "framer-motion";
import { AnalyticsPage } from "./pages/AnalyticsPage";
import { ControllerDecisionsPage } from "./pages/ControllerDecisionsPage";
import { OverviewPage } from "./pages/OverviewPage";
import { PredictionsPage } from "./pages/PredictionsPage";
import { ServicesPage } from "./pages/ServicesPage";
import { SimulationCenterPage } from "./pages/SimulationCenterPage";

type AppRoute = "/" | "/services" | "/experiments" | "/predictions" | "/controller" | "/analytics";

function normalizeRoute(pathname: string): AppRoute {
  if (pathname.startsWith("/services")) return "/services";
  if (pathname.startsWith("/experiments")) return "/experiments";
  if (pathname.startsWith("/predictions")) return "/predictions";
  if (pathname.startsWith("/controller")) return "/controller";
  if (pathname.startsWith("/analytics")) return "/analytics";
  return "/";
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
      ) : route === "/experiments" ? (
        <SimulationCenterPage onNavigate={navigate} />
      ) : route === "/predictions" ? (
        <PredictionsPage onNavigate={navigate} />
      ) : route === "/controller" ? (
        <ControllerDecisionsPage onNavigate={navigate} />
      ) : route === "/analytics" ? (
        <AnalyticsPage onNavigate={navigate} />
      ) : (
        <OverviewPage onNavigate={navigate} />
      )}
    </MotionConfig>
  );
}

export default App;
