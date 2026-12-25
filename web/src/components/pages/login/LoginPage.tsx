// **端网页登录/注册：不要用 sha256 签名，优先 RSA 加密密码 + 验证码 + 限流；
// 内部后台登录，想加可以加，但别指望它防逆向爆破。**

import { authApi } from "@/services/authApi";
import { workspaceApi, type InvitationPreviewResult } from "@/services/workspaceApi";
import { useAuthStore } from "@/stores/authStore";
import JSEncrypt from "jsencrypt";
import React, { useEffect, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router";

import "./LoginPage.css";

interface AuthPageProps {
  /** 页面模式：signin（登录）或 signup（注册） */
  mode?: "signin" | "signup";
}

export default function Login({ mode = "signin" }: AuthPageProps) {
  const isSignup = mode === "signup";
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  // 未注册用户通过邀请链接进入 /signup?inviteToken=xxx 时提取令牌
  const inviteToken = searchParams.get("inviteToken") || "";

  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [verifyCode, setVerifyCode] = useState("");

  const [countdown, setCountdown] = useState(0); // 倒计时
  const [isSubmitting, setIsSubmitting] = useState(false); // 防止重复点击
  const [publicKey, setPublicKey] = useState("");
  const [inviteInfo, setInviteInfo] = useState<InvitationPreviewResult | null>(null);
  const [errorMsg, setErrorMsg] = useState("");

  // 1. 拉取 RSA 公钥
  useEffect(() => {
    let ignore = false;

    const fetchPublicKey = async (): Promise<void> => {
      try {
        const data = await authApi.getPublicKey();
        if (!ignore) setPublicKey(data.publicKey);
      } catch (error) {
        if (!ignore) {
          setErrorMsg(error instanceof Error ? error.message : "获取公钥失败，请重试");
        }
      }
    };
    fetchPublicKey();
    return () => {
      ignore = true;
    };
  }, []);

  // 2. 若注册页 URL 带了 inviteToken，预先拉取邀请信息并自动回填邮箱
  useEffect(() => {
    if (!isSignup || !inviteToken) {
      setInviteInfo(null);
      return;
    }
    let ignore = false;
    workspaceApi
      .previewInvitation(inviteToken)
      .then((info) => {
        if (!ignore) {
          setInviteInfo(info);
          setEmail(info.email);
        }
      })
      .catch((error) => {
        if (!ignore) {
          setErrorMsg(error instanceof Error ? error.message : "邀请链接无效或已过期");
        }
      });
    return () => {
      ignore = true;
    };
  }, [isSignup, inviteToken]);

  // 3. 切换登录/注册模式时清空错误提示与确认密码
  useEffect(() => {
    setErrorMsg("");
    setConfirmPassword("");
  }, [mode]);

  // 4. 倒计时定时器，组件卸载时清除防止内存泄漏
  const isCounting = countdown > 0;
  useEffect(() => {
    if (!isCounting) return;

    const timer = setInterval(() => {
      setCountdown((prev) => prev - 1);
    }, 1000);
    return () => clearInterval(timer);
  }, [isCounting]);

  const handleGetCode = async (): Promise<void> => {
    const trimmedEmail = email.trim().toLowerCase();
    if (!trimmedEmail) {
      setErrorMsg("请输入邮箱");
      return;
    }

    setErrorMsg("");
    try {
      await authApi.getCode(trimmedEmail);
      setCountdown(60);
    } catch (error) {
      setErrorMsg(error instanceof Error ? error.message : "发送验证码失败，请重试");
    }
  };

  const handleSubmit = async (e: React.FormEvent<HTMLFormElement>): Promise<void> => {
    e.preventDefault();
    setErrorMsg("");

    const trimmedEmail = email.trim().toLowerCase();
    if (!trimmedEmail || !password || !verifyCode) {
      setErrorMsg(isSignup ? "请填写完整的注册信息" : "请填写完整的登录信息");
      return;
    }

    if (isSignup) {
      if (password.length < 6) {
        setErrorMsg("密码长度不能少于 6 位");
        return;
      }
      if (password !== confirmPassword) {
        setErrorMsg("两次输入的密码不一致");
        return;
      }
    }

    if (!publicKey) {
      setErrorMsg("加密公钥尚未加载，请稍后重试");
      return;
    }

    setIsSubmitting(true);

    try {
      const encrypt = new JSEncrypt();
      encrypt.setPublicKey(publicKey);
      const encryptedPassword = encrypt.encrypt(password);
      if (!encryptedPassword) {
        throw new Error("密码加密失败，请重试");
      }

      const data = isSignup
        ? await authApi.signup({
            email: trimmedEmail,
            password: encryptedPassword,
            verifyCode: verifyCode.trim(),
            inviteToken: inviteToken || undefined,
          })
        : await authApi.signin({
            email: trimmedEmail,
            password: encryptedPassword,
            verifyCode: verifyCode.trim(),
          });

      // Zustand 自动保存 token、user、currentWorkspaceId 与 workspaces 列表
      useAuthStore.getState().login(data.token, data.user);
      navigate("/", { replace: true });
    } catch (error) {
      setErrorMsg(error instanceof Error ? error.message : "网络异常，请重试");
    } finally {
      setIsSubmitting(false);
    }
  };

  return (
    <div className="login">
      <form className="login-form" onSubmit={handleSubmit}>
        <p className="login-header">{isSignup ? "注册" : "登录"}</p>

        {inviteInfo && (
          <div className="login-banner">
            受邀加入工作空间「{inviteInfo.workspaceName}」（角色：{inviteInfo.role}）
          </div>
        )}

        {errorMsg && <div className="login-error">{errorMsg}</div>}

        <input
          required
          className="login-input-user"
          type="email"
          placeholder="邮箱"
          value={email}
          disabled={Boolean(inviteInfo)}
          onChange={(e) => setEmail(e.target.value)}
        />
        <input
          className="login-input-pwd"
          type="password"
          placeholder={isSignup ? "密码（至少 6 位）" : "密码"}
          value={password}
          required
          onChange={(e) => setPassword(e.target.value)}
        />
        {isSignup && (
          <input
            className="login-input-confirm-pwd"
            type="password"
            placeholder="确认密码"
            value={confirmPassword}
            required
            onChange={(e) => setConfirmPassword(e.target.value)}
          />
        )}
        <input
          className="login-input-code"
          type="text"
          placeholder="验证码"
          value={verifyCode}
          required
          onChange={(e) => setVerifyCode(e.target.value)}
        />
        <button
          type="button"
          className="secondary-btn login-getcode-btn"
          onClick={handleGetCode}
          disabled={isCounting}
        >
          {isCounting ? `重新获取 (${countdown}s)` : "获取验证码"}
        </button>
        <button type="submit" className="primary-btn login-btn" disabled={isSubmitting}>
          {isSubmitting ? (isSignup ? "注册中..." : "登录中...") : isSignup ? "注册" : "登录"}
        </button>

        <div className="login-footer">
          {isSignup ? (
            <>
              已有账号？<Link to="/signin">去登录</Link>
            </>
          ) : (
            <>
              还没有账号？<Link to="/signup">去注册</Link>
            </>
          )}
        </div>
      </form>
    </div>
  );
}
