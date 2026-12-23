import { MotionConfig } from "framer-motion";
import { OverviewPage } from "./pages/OverviewPage";

export function App() {
  return (
    <MotionConfig reducedMotion="user">
      <OverviewPage />
    </MotionConfig>
  );
}

export default App;
