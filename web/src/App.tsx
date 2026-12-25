import Footer from "@/components/layout/Footer";
import Header from "@/components/layout/Header";
import AgentPage from "@/components/pages/agent/AgentPage";
import Home from "@/components/pages/home/HomePage";
import Login from "@/components/pages/login/LoginPage";
import VirtualListPage from "@/demo/memo/VirtualListPageDemo";
import { Navigate, Route, Routes } from "react-router";
import "./App.css";
import { useAuthStore } from "./stores/authStore";

interface RequireAuthProps {
  children: React.ReactNode;
}

function RequireAuth({ children }: RequireAuthProps) {
  const user = useAuthStore((s) => s.user);
  if (!user) return <Navigate to="/signin" replace />;
  return <>{children}</>;
}

function RedirectIfAuth({ children }: RequireAuthProps) {
  const user = useAuthStore((s) => s.user);
  if (user) return <Navigate to="/" replace />;
  return <>{children}</>;
}

function App() {
  return (
    <div className="app-layout">
      <Header />
      <main className="app-main">
        <Routes>
          <Route
            path="/signin"
            element={
              <RedirectIfAuth>
                <Login mode="signin" />
              </RedirectIfAuth>
            }
          />
          <Route
            path="/signup"
            element={
              <RedirectIfAuth>
                <Login mode="signup" />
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
      </main>
      <Footer />
    </div>
  );
}

export default App;
