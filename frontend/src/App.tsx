import { useCallback, useEffect, useRef, useState } from "react";
import { ArrowLeft } from "lucide-react";
import { MotionConfig } from "framer-motion";
import {
  NeuralNetworkCanvas,
  type NeuralRoute,
} from "./components/neural/NeuralNetworkCanvas";
import { TransitionParticles } from "./components/neural/TransitionParticles";
import { AboutPage } from "./pages/AboutPage";
import { AnalyticsPage } from "./pages/AnalyticsPage";
import { ControllerDecisionsPage } from "./pages/ControllerDecisionsPage";
import { OverviewPage } from "./pages/OverviewPage";
import { PredictionsPage } from "./pages/PredictionsPage";
import { ServicesPage } from "./pages/ServicesPage";
import { SimulationCenterPage } from "./pages/SimulationCenterPage";
import { CONSTELLATION_SERVICES, type ConstellationServiceId } from "./types/constellation";

function normalizeRoute(pathname: string): NeuralRoute {
  const path = pathname.split("?")[0] ?? "/";
  if (path.startsWith("/about")) return "/about";
  if (path.startsWith("/services")) return "/services";
  if (path.startsWith("/experiments")) return "/experiments";
  if (path.startsWith("/predictions")) return "/predictions";
  if (path.startsWith("/controller")) return "/controller";
  if (path.startsWith("/analytics")) return "/analytics";
  return "/";
}

function parseServiceParam(href: string): ConstellationServiceId | undefined {
  const queryIndex = href.indexOf("?");
  if (queryIndex === -1) return undefined;
  const param = new URLSearchParams(href.slice(queryIndex)).get("service");
  return CONSTELLATION_SERVICES.some((s) => s.id === param)
    ? (param as ConstellationServiceId)
    : undefined;
}

export function App() {
  const [initialRoute] = useState<NeuralRoute>(() =>
    typeof window !== "undefined" ? normalizeRoute(window.location.pathname) : "/",
  );
  const [route, setRoute] = useState<NeuralRoute>(initialRoute);
  const [selectedService, setSelectedService] = useState<ConstellationServiceId | undefined>(() =>
    typeof window !== "undefined" ? parseServiceParam(window.location.search) : undefined,
  );
  // Direct link or refresh to an inner page opens straight away without fly-in
  const [overlayVisible, setOverlayVisible] = useState<boolean>(initialRoute !== "/");
  const [homeReady, setHomeReady] = useState<boolean>(initialRoute !== "/");
  const [returningToOverview, setReturningToOverview] = useState<boolean>(false);
  const overlayRef = useRef<HTMLDivElement | null>(null);
  const backBtnRef = useRef<HTMLButtonElement | null>(null);
  const savedScrollYRef = useRef<number>(0);
  const openedFromOverviewRef = useRef<boolean>(false);
  const returnFallbackTimerRef = useRef<number | null>(null);
  const transitionSeqRef = useRef<number>(0);
  const [particleTransition, setParticleTransition] = useState<{
    mode: "assemble" | "dissolve";
    key: number;
  } | null>(null);

  const triggerParticles = useCallback((mode: "assemble" | "dissolve") => {
    transitionSeqRef.current += 1;
    setParticleTransition({ mode, key: transitionSeqRef.current });
  }, []);

  const finishOverviewReturn = useCallback(() => {
    if (returnFallbackTimerRef.current !== null && typeof window !== "undefined") {
      window.clearTimeout(returnFallbackTimerRef.current);
      returnFallbackTimerRef.current = null;
    }
    if (typeof window !== "undefined") {
      window.scrollTo(0, savedScrollYRef.current);
    }
    openedFromOverviewRef.current = false;
    setReturningToOverview(false);
  }, []);

  const beginReturnFromInner = useCallback(() => {
    triggerParticles("dissolve");
    if (openedFromOverviewRef.current) {
      const reduced =
        typeof window !== "undefined" &&
        window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
      if (reduced || (typeof document !== "undefined" && document.hidden)) {
        finishOverviewReturn();
        return;
      }
      if (typeof window !== "undefined") {
        window.scrollTo(0, 0);
      }
      setReturningToOverview(true);
      if (returnFallbackTimerRef.current !== null && typeof window !== "undefined") {
        window.clearTimeout(returnFallbackTimerRef.current);
      }
      if (typeof window !== "undefined") {
        returnFallbackTimerRef.current = window.setTimeout(() => {
          finishOverviewReturn();
        }, 1100);
      }
    } else if (typeof window !== "undefined") {
      requestAnimationFrame(() => {
        window.scrollTo(0, savedScrollYRef.current);
      });
    }
  }, [finishOverviewReturn, triggerParticles]);

  useEffect(() => {
    return () => {
      if (returnFallbackTimerRef.current !== null && typeof window !== "undefined") {
        window.clearTimeout(returnFallbackTimerRef.current);
      }
    };
  }, []);

  useEffect(() => {
    const handlePopState = () => {
      const next = normalizeRoute(window.location.pathname);
      setSelectedService(parseServiceParam(window.location.search));
      setRoute((prev) => {
        if (prev !== "/" && next === "/") {
          beginReturnFromInner();
        }
        return next;
      });
      setOverlayVisible(next !== "/");
    };
    window.addEventListener("popstate", handlePopState);
    return () => window.removeEventListener("popstate", handlePopState);
  }, [beginReturnFromInner]);

  const navigate = useCallback((href: string) => {
    const next = normalizeRoute(href);
    const nextService = parseServiceParam(href);
    if (nextService) {
      setSelectedService(nextService);
    }
    if (typeof window !== "undefined") {
      const currentFull = `${window.location.pathname}${window.location.search}`;
      if (currentFull !== href) {
        window.history.pushState(null, "", href);
      }
    }
    setRoute((prev) => {
      if (prev === "/" && next !== "/") {
        if (typeof window !== "undefined") {
          savedScrollYRef.current = window.scrollY;
        }
        openedFromOverviewRef.current = Boolean(nextService);
        if (returnFallbackTimerRef.current !== null && typeof window !== "undefined") {
          window.clearTimeout(returnFallbackTimerRef.current);
          returnFallbackTimerRef.current = null;
        }
        setReturningToOverview(false);
      }
      if (prev !== "/" && next === "/") {
        beginReturnFromInner();
      }
      if (prev !== "/" && next !== "/") {
        setOverlayVisible(true);
      } else if (next === "/") {
        setOverlayVisible(false);
      }
      return next;
    });
  }, [beginReturnFromInner]);

  const leaveToNetwork = useCallback(() => {
    navigate("/");
  }, [navigate]);

  const handleFlyInComplete = useCallback(() => {
    setOverlayVisible(true);
    triggerParticles("assemble");
  }, [triggerParticles]);

  const handleZoomOutComplete = useCallback(() => {
    if (openedFromOverviewRef.current) {
      finishOverviewReturn();
    }
  }, [finishOverviewReturn]);

  // Scroll inner page to top when opened or switched, and move focus to the back arrow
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
      if (document.querySelector("dialog[open]")) return;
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
  const hideOverview = isInnerRoute || returningToOverview;

  return (
    <MotionConfig reducedMotion="user">
      <div className="min-h-screen bg-black text-zinc-100">
        <NeuralNetworkCanvas
          activeRoute={route}
          skipInitialFlyIn={initialRoute !== "/"}
          onSelectRoute={navigate}
          onFlyInComplete={handleFlyInComplete}
          onZoomOutComplete={handleZoomOutComplete}
          onIntroComplete={() => setHomeReady(true)}
          overlayVisible={overlayVisible}
        />
        <div
          aria-hidden={hideOverview}
          inert={hideOverview ? true : undefined}
          className={`transition-opacity duration-500 ${
            hideOverview ? "invisible pointer-events-none opacity-0" : "opacity-100"
          }`}
        >
          <OverviewPage onNavigate={navigate} active={!hideOverview} ready={homeReady} />
        </div>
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
          <button
            ref={backBtnRef}
            type="button"
            onClick={leaveToNetwork}
            aria-label="Back to network"
            className="group sticky top-3 left-3 z-50 mt-3 ml-3 inline-flex h-10 w-10 cursor-pointer items-center justify-center rounded-full border-0 bg-transparent text-white/80 transition-colors hover:text-[#DCEDFF] hover:drop-shadow-[0_0_8px_rgba(140,192,255,0.45)] focus-visible:outline focus-visible:outline-1 focus-visible:outline-[#DCEDFF]"
          >
            <ArrowLeft
              className="h-5 w-5 transition-transform duration-200 group-hover:-translate-x-0.5"
              aria-hidden="true"
            />
          </button>

          {route === "/about" ? (
            <AboutPage onNavigate={navigate} />
          ) : route === "/services" ? (
            <ServicesPage
              onNavigate={navigate}
              selectedService={selectedService}
              onSelectService={(id) => navigate(`/services?service=${id}`)}
            />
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

      {particleTransition && (
        <TransitionParticles
          key={particleTransition.key}
          mode={particleTransition.mode}
          onComplete={() => setParticleTransition(null)}
        />
      )}
    </MotionConfig>
  );
}

export default App;
