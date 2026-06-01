# 图3-X 系统核心数据表 E-R 图

> **论文排版说明**：将下方 Mermaid 代码复制到 [Mermaid Live Editor](https://mermaid.live) 导出为 PNG/SVG 后插入 Word；图题建议为「图3-X 系统核心数据表 E-R 图」，X 按本章图序自行替换。虚线表示应用层逻辑关联、无数据库外键约束。

**图3-X 系统核心数据表 E-R 图**

```mermaid
%%{init: {"theme":"base","themeVariables":{"fontFamily":"system-ui, Segoe UI, PingFang SC, Microsoft YaHei, sans-serif","primaryColor":"#EEF2FF","primaryTextColor":"#1E293B","primaryBorderColor":"#6366F1","lineColor":"#64748B","tertiaryColor":"#F8FAFC"},"er":{"layoutDirection":"TB","minEntityWidth":120,"minEntityHeight":80}}}%%
erDiagram
    users ||--o{ teacher_documents : "uploaded_by"
    users ||--o{ grading_rules : "created_by"
    users ||--o{ batch_grading_results : "grader_id"
    users ||--o{ batch_grading_tasks : "user_id"
    users ||--o{ history_documents : "uploaded_by"
    users ||--o{ user_llm_configs : "user_id"

    teacher_documents ||--o{ batch_grading_results : "teacher_document_id"

    history_documents }o..o{ paper_fingerprints : "paper_id 逻辑对应"
    grading_rules }o..o{ batch_grading_results : "应用层关联"

    users {
        int id PK "主键"
        string name "显示姓名"
        string email "邮箱"
        datetime created_at "创建时间"
        datetime updated_at "更新时间"
    }

    teacher_documents {
        int id PK "主键"
        string filename "文件名"
        string file_path "保存路径"
        int file_size "文件大小"
        string title "报告题目"
        string course_name "课程名称"
        string student_id "学号"
        string student_name "学生姓名"
        int uploaded_by FK "上传用户"
    }

    grading_rules {
        int id PK "主键"
        string name "规则名称"
        text description "规则描述"
        string course_name "所属课程"
        string section_type "章节类型"
        float max_score "满分"
        int priority "优先级"
        text prompt_template "提示词模板"
        boolean is_active "是否启用"
        int created_by FK "创建人"
    }

    batch_grading_results {
        int id PK "主键"
        int grader_id FK "批改用户"
        int teacher_document_id FK "关联教师文档"
        float total_score "总分"
        text overall_comment "总评"
        text ai_analysis_json "AI分析结果"
        text improvement_suggestions "改进建议"
        text manual_scores_json "教师调整"
    }

    batch_grading_tasks {
        int id PK "主键"
        int user_id FK "所属用户"
        int total_count "总条数"
        int completed_count "已完成数"
        enum status "任务状态"
    }

    history_documents {
        int id PK "主键"
        string filename "文件名"
        string file_path "文件路径"
        int file_size "文件大小"
        int uploaded_by FK "上传用户"
    }

    plagiarism_check_tasks {
        string id PK "主键 UUID"
        string mode "检测模式"
        enum status "任务状态"
        int progress_total "总条数"
        int progress_current "已完成数"
        int max_docs_param "查重文档上限"
        text result_json "查重结果"
    }

    paper_fingerprints {
        int id PK "主键"
        string paper_id UK "对应历史文档"
        bigint simhash "64位 SimHash"
    }

    user_llm_configs {
        int id PK "主键"
        int user_id FK "所属用户"
        string config_name "配置名称"
        string api_key "API密钥"
        string api_base "API Base URL"
        string model "模型名"
        int timeout "超时秒数"
        int max_retries "最大重试"
        int request_interval_seconds "请求间隔"
        string provider_name "供应商"
        boolean is_active "是否启用"
    }
```

## 图注（可写入正文）

本图展示了系统九个核心数据表及其关联关系。以 `users` 为中心，分别关联教师文档、评分规则、批改结果、批量任务、历史文档及 LLM 配置等业务实体；`batch_grading_results` 通过 `teacher_document_id` 关联待批改文档；查重子系统由 `history_documents`、`paper_fingerprints` 与 `plagiarism_check_tasks` 协同完成，其中 `paper_fingerprints.paper_id` 在语义上对应历史文档标识，未建立数据库外键；`plagiarism_check_tasks` 为独立任务表，不直接关联用户。`grading_rules` 与批改结果之间由应用层按课程与章节类型匹配，亦无表级外键。
