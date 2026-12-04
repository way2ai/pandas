import logo from "../assets/react.svg";
import "./Header.css";

import { NavLink, useNavigate } from "react-router";
import { useAuthStore } from "../store/AuthStore";

interface NavItem {
  path: string;
  label: string;
}

const navItems: NavItem[] = [
  { path: "/", label: "首页" },
  { path: "/agent", label: "智能体" },
];

export default function Header() {
  const user = useAuthStore((s) => s.user);
  const navigate = useNavigate();

  const handleLogout = () => {
    useAuthStore.getState().logout();
    navigate("/login");
  };

  return (
    <div className="header">
      <div className="logo">
        <img src={logo}></img>
      </div>
      <div className="menu">
        {navItems.map((item) => (
          <NavLink
            key={item.path}
            to={item.path}
            className={({ isActive }) => (isActive ? "nav-link active" : "nav-link")}
          >
            {item.label}
          </NavLink>
        ))}
        {!user && (
          <NavLink
            to="/login"
            className={({ isActive }) => (isActive ? "nav-link active" : "nav-link")}
          >
            登录
          </NavLink>
        )}
        {user && <p onClick={handleLogout}>登出</p>}
        {user && <p>欢迎, {user.name}</p>}
      </div>
    </div>
  );
}
