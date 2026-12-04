import "./Header.css";
import logo from "../assets/react.svg";

import { useAuthStore } from "../store/AuthStore";

export default function Header() {
  const user = useAuthStore((s) => s.user);
  return (
    <div className="header">
      <div className="logo">
        <img src={logo}></img>
      </div>
      <div className="menu">
        <p>首页</p>
        <p>联系</p>
        {!user && <p>登录/注册</p>}
        {user && <p onClick={useAuthStore.getState().logout}>登出</p>}
        {user && <p>欢迎, {user.name}</p>}
      </div>
    </div>
  );
}
