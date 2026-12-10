import { LockOutlined, ReadOutlined, UserOutlined } from "@ant-design/icons";
import { Alert, Button, Card, Form, Input } from "antd";
import { useState } from "react";
import { Navigate, useNavigate, useSearchParams } from "react-router-dom";
import { Account, errorText, http } from "../../api";
import { useAuth } from "../../auth";
import { safeRedirect } from "../apps";

export default function Login() {
  const { account, signIn } = useAuth();
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  // 登录后回到来的地方（门户、知识库管理或认证管理）；没有时进门户
  const redirect = safeRedirect(params.get("redirect"));
  const forward = (mustChange: boolean) => {
    if (mustChange) navigate(`/change-password?redirect=${encodeURIComponent(redirect)}`, { replace: true });
    else location.replace(redirect);
  };

  if (account?.must_change_password)
    return <Navigate to={`/change-password?redirect=${encodeURIComponent(redirect)}`} replace />;
  if (account) {
    location.replace(redirect);
    return null;
  }

  const submit = async (values: { username: string; password: string }) => {
    setBusy(true);
    setError("");
    try {
      const { data } = await http.post<{ token: string; account: Account }>("/auth/login", values);
      signIn(data.token, data.account);
      forward(data.account.must_change_password);
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="login">
      <div className="login-brand">
        <span className="shell-logo-mark">
          <ReadOutlined />
        </span>
        诊断助手平台
      </div>
      <p className="login-slogan">登录一次，诊断助手、知识库管理、认证管理通用</p>
      <Card className="login-card" title="账号密码登录">
        {error && <Alert type="error" message={error} showIcon style={{ marginBottom: 16 }} />}
        <Form onFinish={submit} requiredMark={false} size="large">
          <Form.Item name="username" rules={[{ required: true, message: "请输入登录名" }]}>
            <Input autoFocus autoComplete="username" prefix={<UserOutlined />} placeholder="登录名" />
          </Form.Item>
          <Form.Item name="password" rules={[{ required: true, message: "请输入密码" }]}>
            <Input.Password autoComplete="current-password" prefix={<LockOutlined />} placeholder="密码" />
          </Form.Item>
          <Button type="primary" htmlType="submit" block loading={busy}>
            登录
          </Button>
        </Form>
        <p className="muted" style={{ margin: "16px 0 0", fontSize: 13 }}>
          没有账号或忘记密码，请联系平台管理员。
        </p>
      </Card>
      <div className="login-foot">诊断助手平台 · 统一登录</div>
    </div>
  );
}
