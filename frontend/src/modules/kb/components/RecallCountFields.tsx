// 知识库的召回数量和返回数量（设计文档第 18 章），新建知识库和知识库设置共用。
import { Form, InputNumber, Space } from "antd";

export const DEFAULT_RECALL_TOP_K = 30;
export const DEFAULT_RERANK_TOP_N = 10;

export default function RecallCountFields() {
  return (
    <Space size={24} wrap align="start">
      <Form.Item
        label="召回数量"
        name="recall_top_k"
        rules={[{ required: true, message: "请填写召回数量" }]}
        extra="先找出多少条候选，1~100。越大越不容易漏，重排序也越慢。"
        style={{ maxWidth: 300 }}
      >
        <InputNumber min={1} max={100} precision={0} style={{ width: 140 }} />
      </Form.Item>
      <Form.Item
        label="返回数量"
        name="rerank_top_n"
        dependencies={["recall_top_k"]}
        rules={[
          { required: true, message: "请填写返回数量" },
          ({ getFieldValue }) => ({
            validator: (_, v?: number) =>
              v == null || v <= (getFieldValue("recall_top_k") ?? 100)
                ? Promise.resolve()
                : Promise.reject(new Error("返回数量不能大于召回数量")),
          }),
        ]}
        extra="最终给调用方多少条，1~50；有重排序时是重排序后保留的条数。"
        style={{ maxWidth: 300 }}
      >
        <InputNumber min={1} max={50} precision={0} style={{ width: 140 }} />
      </Form.Item>
    </Space>
  );
}
