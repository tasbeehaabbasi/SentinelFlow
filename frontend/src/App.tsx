import { useCallback, useEffect, useRef, useState } from "react";
import { MotionConfig } from "framer-motion";
import {
  NeuralNetworkCanvas,
  type NeuralRoute,
} from "./components/neural/NeuralNetworkCanvas";
import { AnalyticsPage } from "./pages/AnalyticsPage";
import { ControllerDecisionsPage } from "./pages/ControllerDecisionsPage";
import { OverviewPage } from "./pages/OverviewPage";
import { PredictionsPage } from "./pages/PredictionsPage";
import { ServicesPage } from "./pages/ServicesPage";
import { SimulationCenterPage } from "./pages/SimulationCenterPage";

function normalizeRoute(pathname: string): NeuralRoute {
  if (pathname.startsWith("/services")) return "/services";
  if (pathname.startsWith("/experiments")) return "/experiments";
  if (pathname.startsWith("/predictions")) return "/predictions";
  if (pathname.startsWith("/controller")) return "/controller";
  if (pathname.startsWith("/analytics")) return "/analytics";
  return "/";
}

export function App() {
  const [initialRoute] = useState<NeuralRoute>(() =>
    typeof window !== "undefined" ? normalizeRoute(window.location.pathname) : "/",
  );
  const [route, setRoute] = useState<NeuralRoute>(initialRoute);
  // Direct link or refresh to an inner page opens straight away without fly-in
  const [overlayVisible, setOverlayVisible] = useState<boolean>(initialRoute !== "/");
  const overlayRef = useRef<HTMLDivElement | null>(null);
  const backBtnRef = useRef<HTMLButtonElement | null>(null);

  useEffect(() => {
    const handlePopState = () => {
      const next = normalizeRoute(window.location.pathname);
      setRoute(next);
      setOverlayVisible(next !== "/");
    };
    window.addEventListener("popstate", handlePopState);
    return () => window.removeEventListener("popstate", handlePopState);
  }, []);

  const navigate = useCallback((href: string) => {
    const next = normalizeRoute(href);
    if (typeof window !== "undefined" && window.location.pathname !== next) {
      window.history.pushState(null, "", next);
    }
    setRoute((prev) => {
      // If switching directly between inner pages, keep overlay visible immediately
      if (prev !== "/" && next !== "/") {
        setOverlayVisible(true);
      } else if (next === "/") {
        setOverlayVisible(false);
      }
      return next;
    });
  }, []);

  const leaveToNetwork = useCallback(() => {
    navigate("/");
  }, [navigate]);

  const handleFlyInComplete = useCallback(() => {
    setOverlayVisible(true);
  }, []);

  // Scroll inner page to top when opened or switched, and move focus to "← network"
  useEffect(() => {
    if (route !== "/" && overlayVisible) {
      if (overlayRef.current) {
        overlayRef.current.scrollTop = 0;
      }
      backBtnRef.current?.focus({ preventScroll: true });
    }
  }, [route, overlayVisible]);

  // Esc returns to the neural network when an inner page is open
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape" && route !== "/") {
        leaveToNetwork();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [route, leaveToNetwork]);

  // Lock body scroll while inner page overlay is active
  useEffect(() => {
    if (typeof document === "undefined") return;
    const prevOverflow = document.body.style.overflow;
    if (route !== "/") {
      document.body.style.overflow = "hidden";
    } else {
      document.body.style.overflow = "";
    }
    return () => {
      document.body.style.overflow = prevOverflow;
    };
  }, [route]);

  const isInnerRoute = route !== "/";

  return (
    <MotionConfig reducedMotion="user">
      <div
        aria-hidden={isInnerRoute}
        // Prevent keyboard focus from reaching hidden network or overview while an inner page is open
        inert={isInnerRoute ? true : undefined}
        className="min-h-screen bg-black text-zinc-100"
      >
        <NeuralNetworkCanvas
          activeRoute={route}
          skipInitialFlyIn={initialRoute !== "/"}
          onSelectRoute={navigate}
          onFlyInComplete={handleFlyInComplete}
          overlayVisible={overlayVisible}
        />
        <OverviewPage onNavigate={navigate} />
      </div>

      {isInnerRoute && (
        <div
          ref={overlayRef}
          role="region"
          aria-label="Active SentinelFlow section"
          className={`fixed inset-0 z-40 overflow-y-auto bg-transparent transition-opacity duration-500 ${
            overlayVisible
              ? "pointer-events-auto opacity-100"
              : "pointer-events-none opacity-0"
          }`}
        >
          <div className="sticky top-0 z-50 border-b border-white/15 bg-black/80 px-4 py-3 sm:px-6">
            <button
              ref={backBtnRef}
              type="button"
              onClick={leaveToNetwork}
              className="cursor-pointer border border-white/35 bg-black px-3.5 py-1.5 font-['IBM_Plex_Mono',monospace] text-[13px] text-white transition-colors hover:border-white hover:bg-white/10 focus-visible:outline focus-visible:outline-1 focus-visible:outline-white"
            >
              ← network (Esc)
            </button>
          </div>

          {route === "/services" ? (
            <ServicesPage onNavigate={navigate} />
          ) : route === "/experiments" ? (
            <SimulationCenterPage onNavigate={navigate} />
          ) : route === "/predictions" ? (
            <PredictionsPage onNavigate={navigate} />
          ) : route === "/controller" ? (
            <ControllerDecisionsPage onNavigate={navigate} />
          ) : (
            <AnalyticsPage onNavigate={navigate} />
          )}
        </div>
      )}
    </MotionConfig>
  );
}

export default App;
