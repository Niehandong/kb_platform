import { ReadOutlined } from "@ant-design/icons";
import { Alert, Button, Card, Form, Input } from "antd";
import { useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { Account, errorText, http } from "../../api";
import { useAuth } from "../../auth";
import { loginUrl, safeRedirect } from "../apps";

export default function ChangePassword() {
  const { account, signIn } = useAuth();
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const redirect = safeRedirect(params.get("redirect"));
  if (!account) {
    location.replace(loginUrl());
    return null;
  }
  const forced = account.must_change_password;

  const submit = async (values: { old_password: string; new_password: string }) => {
    setBusy(true);
    setError("");
    try {
      const { data } = await http.post<{ token: string; account: Account }>("/auth/change-password", {
        old_password: values.old_password,
        new_password: values.new_password,
      });
      signIn(data.token, data.account);
      location.replace(redirect);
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
      <p className="login-slogan">
        {forced ? "首次登录，请先设置你自己的密码" : `为 ${account.display_name} 修改登录密码`}
      </p>
      <Card title="修改密码" className="login-card" style={{ width: 420 }}>
        {forced && (
          <Alert
            type="info"
            showIcon
            style={{ marginBottom: 16 }}
            message="当前密码是管理员设置的一次性密码，需要先改成你自己的密码。"
          />
        )}
        {error && <Alert type="error" message={error} showIcon style={{ marginBottom: 16 }} />}
        <Form layout="vertical" onFinish={submit} requiredMark={false}>
          <Form.Item label="当前密码" name="old_password" rules={[{ required: true, message: "请输入当前密码" }]}>
            <Input.Password autoFocus autoComplete="current-password" />
          </Form.Item>
          <Form.Item label="新密码" name="new_password" rules={[{ required: true, message: "请输入新密码" }]}>
            <Input.Password autoComplete="new-password" />
          </Form.Item>
          <Form.Item
            label="再输入一次新密码"
            name="confirm"
            dependencies={["new_password"]}
            rules={[
              { required: true, message: "请再输入一次新密码" },
              ({ getFieldValue }) => ({
                validator: (_, value) =>
                  !value || value === getFieldValue("new_password")
                    ? Promise.resolve()
                    : Promise.reject(new Error("两次输入的新密码不一样")),
              }),
            ]}
          >
            <Input.Password autoComplete="new-password" />
          </Form.Item>
          <Button type="primary" htmlType="submit" loading={busy}>
            保存新密码
          </Button>
          {!forced && (
            <Button style={{ marginLeft: 8 }} onClick={() => navigate(-1)}>
              取消
            </Button>
          )}
        </Form>
      </Card>
    </div>
  );
}
