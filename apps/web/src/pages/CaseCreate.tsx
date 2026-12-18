import { Alert, Button, Card, Col, Form, Input, InputNumber, Row, Select, Space, Upload } from 'antd';
import type { UploadFile } from 'antd';
import { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { api, errorMessage } from '../api';
import { categoryLabel } from '../format';
import { useRole } from '../role';

const MATERIALS = {
  travel: [['invoice', '发票'], ['bank_statement', '银行流水'], ['approval_email', '审批邮件']],
  meal: [['invoice', '发票'], ['receipt', '收据']],
  office_supplies: [['invoice', '发票']],
} as const;

type Category = keyof typeof MATERIALS;
interface Reimbursement {
  category: Category;
  amount: number;
  description?: string;
}
interface Draft {
  id: string;
  uploaded: string[];
}

export function CaseCreate() {
  const navigate = useNavigate();
  const { userId } = useRole();
  const [form] = Form.useForm<Reimbursement>();
  const category = Form.useWatch('category', form) ?? 'travel';
  const [files, setFiles] = useState<Record<string, UploadFile[]>>({});
  const [draft, setDraft] = useState<Draft | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState('');

  async function submit(values: Reimbursement) {
    setError('');
    setSubmitting(true);
    try {
      let saved = draft;
      if (!saved) {
        const created = await api.createCase({
          employee_id: userId,
          category: values.category,
          amount: values.amount,
          description: values.description?.trim() ?? '',
        });
        saved = { id: created.id, uploaded: [] };
        setDraft(saved);
      }
      for (const [type, label] of MATERIALS[values.category]) {
        if (saved.uploaded.includes(type)) continue;
        const file = files[type]?.[0]?.originFileObj;
        if (!file) throw new Error(`请选择${label}`);
        await api.uploadDocument(saved.id, file, type);
        saved = { ...saved, uploaded: [...saved.uploaded, type] };
        setDraft(saved);
      }
      const result = await api.runCase(saved.id, { auto_submit: false, mode: 'single_agent_verifier' });
      navigate(`/cases/${saved.id}`, {
        state: { flash: result.errors?.length ? '报销已保存，请查看审核结果。' : '已提交报销，请查看处理进度。' },
      });
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setSubmitting(false);
    }
  }

  const ready = MATERIALS[category].every(([type]) => Boolean(files[type]?.length || draft?.uploaded.includes(type)));

  return (
    <div className="page page--narrow">
      <header className="page-toolbar"><h1>发起报销</h1></header>
      {error && <Alert type="error" showIcon message={error} />}
      <Form form={form} layout="vertical" initialValues={{ category: 'travel' }} onFinish={(values) => void submit(values)}>
        <Space direction="vertical" size={16} style={{ width: '100%' }}>
          <Card title="报销信息">
            <Row gutter={16}>
              <Col xs={24} sm={12}>
                <Form.Item name="category" label="报销类型" rules={[{ required: true }]}>
                  <Select disabled={Boolean(draft) || submitting} options={(Object.keys(MATERIALS) as Category[]).map(
                    (value) => ({ value, label: categoryLabel(value) }),
                  )} />
                </Form.Item>
              </Col>
              <Col xs={24} sm={12}>
                <Form.Item name="amount" label="申请金额（价税合计，元）" rules={[{ required: true, message: '请输入申请金额' }]}>
                  <InputNumber min={0.01} precision={2} disabled={Boolean(draft) || submitting} style={{ width: '100%' }} />
                </Form.Item>
              </Col>
            </Row>
            <Form.Item name="description" label="报销事由">
              <Input.TextArea rows={3} disabled={Boolean(draft) || submitting} placeholder="例如：上海出差住宿费用" />
            </Form.Item>
          </Card>
          <Card title="报销凭证" extra="支持 PDF、图片和文本文件">
            <Space direction="vertical" size={16}>
              {MATERIALS[category].map(([type, label]) => (
                <Upload
                  key={type}
                  accept=".pdf,.png,.jpg,.jpeg,.webp,.bmp,.tiff,.txt,.md"
                  beforeUpload={() => false}
                  disabled={submitting || draft?.uploaded.includes(type)}
                  fileList={files[type] ?? []}
                  maxCount={1}
                  onChange={({ fileList }) => setFiles((current) => ({ ...current, [type]: fileList }))}
                >
                  <Button disabled={submitting || draft?.uploaded.includes(type)}>
                    {draft?.uploaded.includes(type) ? `${label}已上传` : `选择${label}`}
                  </Button>
                </Upload>
              ))}
            </Space>
          </Card>
          <Space>
            <Button onClick={() => navigate(draft ? `/cases/${draft.id}` : '/cases')} disabled={submitting}>
              {draft ? '查看已保存报销单' : '返回'}
            </Button>
            <Button type="primary" htmlType="submit" loading={submitting} disabled={!ready}>
              {draft ? '继续提交' : '提交审核'}
            </Button>
          </Space>
          {!ready && <span>请选齐上方凭证后提交。</span>}
        </Space>
      </Form>
    </div>
  );
}
