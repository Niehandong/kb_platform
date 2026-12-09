// 切分设置的表单项。放在任意 Form 里，字段名前缀由 name 指定。
// 切分方式建库时选定（lockedMode 为空时可选），之后只能改参数（设计文档第 22 章）。
import { Form, Input, InputNumber, Radio } from "antd";
import { ChunkMode, DEFAULT_CHUNK_CONFIGS, MODE_TEXT } from "../../../api";

// 存下来的分隔符里可能是真的换行，输入框里统一显示成 \n、\t 的写法
const showEscapes = (value?: string) => ({
  value: value?.replace(/\n/g, "\\n").replace(/\t/g, "\\t"),
});

const MODE_HELP: Record<ChunkMode, string> = {
  general: "按分隔符切开，一段一片；超长的段再按长度细切。适合问答文件和普通文档。",
  parent_child: "先切出较长的父段，再在父段里切出短的子段。用子段匹配问题，返回整个父段作为上下文。",
};

export default function ChunkConfigFields({
  name = "chunk_config",
  lockedMode,
}: {
  name?: string;
  /** 知识库已经选定的方式；为空时（新建知识库）可以选 */
  lockedMode?: ChunkMode;
}) {
  const form = Form.useFormInstance();
  const watched = Form.useWatch([name, "mode"]) as ChunkMode | undefined;
  const mode: ChunkMode = lockedMode ?? watched ?? "general";
  const parentChild = mode === "parent_child";

  return (
    <>
      {lockedMode ? (
        <Form.Item label="切分方式" extra={MODE_HELP[mode] + "建库时选定，不能修改。"} style={{ marginBottom: 12 }}>
          <span>{MODE_TEXT[mode]}</span>
        </Form.Item>
      ) : (
        <Form.Item
          label="切分方式"
          name={[name, "mode"]}
          extra={MODE_HELP[mode] + "建库后不能修改。"}
          style={{ marginBottom: 12 }}
        >
          <Radio.Group
            options={[
              { value: "general", label: MODE_TEXT.general },
              { value: "parent_child", label: MODE_TEXT.parent_child },
            ]}
            // 换方式时参数换成那种方式的默认值
            onChange={(e) => form.setFieldValue(name, { ...DEFAULT_CHUNK_CONFIGS[e.target.value as ChunkMode] })}
          />
        </Form.Item>
      )}
      <Form.Item
        label={parentChild ? "父段分隔符" : "分隔符"}
        name={[name, "separator"]}
        getValueProps={showEscapes}
        extra={
          parentChild
            ? "按它切出父段。换行写成 \\n，空行写成 \\n\\n。"
            : "按它切开，一段一片，不合并；分隔符本身不留在切片里。换行写成 \\n，空行写成 \\n\\n；问答文件可以写 ## query："
        }
        rules={[{ required: true, message: "请填写分隔符" }]}
      >
        <Input placeholder="例如 \n\n" style={{ maxWidth: 320 }} />
      </Form.Item>
      <Form.Item
        label={parentChild ? "父段最大长度" : "最大长度"}
        name={[name, "max_length"]}
        extra="超过这个字数的段，在句子边界再切开。"
      >
        <InputNumber min={100} max={4000} step={50} addonAfter="字" />
      </Form.Item>
      {parentChild ? (
        <>
          <Form.Item
            label="子段分隔符"
            name={[name, "child_separator"]}
            getValueProps={showEscapes}
            extra="在每个父段里按它切出子段，默认按行。"
            rules={[{ required: true, message: "请填写子段分隔符" }]}
          >
            <Input placeholder="例如 \n" style={{ maxWidth: 320 }} />
          </Form.Item>
          <Form.Item
            label="子段最大长度"
            name={[name, "child_max_length"]}
            extra="子段越短，匹配越准。不能超过父段最大长度。"
          >
            <InputNumber min={50} max={4000} step={50} addonAfter="字" />
          </Form.Item>
        </>
      ) : (
        <Form.Item
          label="重叠"
          name={[name, "overlap"]}
          extra="超长的段细切时，相邻两片重叠的字数，不能超过最大长度的一半。"
        >
          <InputNumber min={0} max={1000} step={10} addonAfter="字" />
        </Form.Item>
      )}
    </>
  );
}
