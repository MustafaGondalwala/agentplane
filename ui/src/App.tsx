import { LocationProvider, Route, Router } from "preact-iso";
import { HomePage } from "./pages/HomePage";

export function App() {
  return (
    <LocationProvider>
      <Router>
        <Route path="/" component={HomePage} />
        <Route default component={HomePage} />
      </Router>
    </LocationProvider>
  );
}
