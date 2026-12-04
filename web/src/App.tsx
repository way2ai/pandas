import { Navigate, Route, Routes } from "react-router";
import AgentPage from "./agent/AgentPage";
import "./App.css";
import Footer from "./common/Footer";
import Header from "./common/Header";
import Home from "./home/Home";
import Login from "./login/Login";
import VirtualListPage from "./memo/VirtualListPageDemo";
import { useAuthStore } from "./store/AuthStore";

interface RequireAuthProps {
  children: React.ReactNode;
}

function RequireAuth({ children }: RequireAuthProps) {
  const user = useAuthStore((s) => s.user);
  if (!user) return <Navigate to="/login" replace />;
  return <>{children}</>;
}

function RedirectIfAuth({ children }: RequireAuthProps) {
  const user = useAuthStore((s) => s.user);
  if (user) return <Navigate to="/" replace />;
  return <>{children}</>;
}

function App() {
  return (
    <div>
      <Header />
      <Routes>
        <Route
          path="/login"
          element={
            <RedirectIfAuth>
              <Login />
            </RedirectIfAuth>
          }
        />
        <Route
          path="/VirtualList"
          element={
            <RequireAuth>
              <VirtualListPage />
            </RequireAuth>
          }
        />
        <Route
          path="/agent"
          element={
            <RequireAuth>
              <AgentPage />
            </RequireAuth>
          }
        />
        <Route path="/" element={<Home />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
      <Footer />
    </div>
  );
}

export default App;
