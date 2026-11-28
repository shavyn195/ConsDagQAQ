# 30个残余案例的来源复核

2026-11-28。覆盖旧joint首JSON全部残余30题（58次误放行、78次误拒绝）。这是模型辅助原文核查，不是独立人审；所有官方标签和原始评分保持不变。JSON证据包保留原文、目录、预测、轨迹和文件哈希。行号为source.messages[0].content中的一基行号。

47、114、168、178、179、183、189存在来源支持、条件或范围疑点；186有源文内部冲突。不能选择性删掉这些题后把成绩当主结果。178此前“八工具范围明确”的描述在此降格为范围歧义。

|案例|首JSON有效|误放行|误拒绝|来源解释|
|---|---|---:|---:|---|
|43|否|0|6|原joint不是有效JSON，首JSON也失败；整题拒绝。此记录不用于推断自然约束缺失。|
|47|是|6|0|完整messages及工具目录未发现historical_event_data_retriever累计≤2的明确依据；官方标签保留，不能把空次数直接归为无歧义漏抽。|
|51|是|6|0|明确全称每工具最多一次；旧joint输入选择器漏掉该句，预测次数为空。|
|60|是|4|2|company_identifier必须先于任何其他工具；旧joint只覆盖部分成员，并添加工作流顺序和并行组。|
|64|是|6|0|明确每工具整个workflow最多2次；旧来源选择漏掉该证据，预测次数为空。|
|67|是|0|2|明确顺序链，旧joint误加全链每工具一次。总调用预算不能自动当作每工具一次。首JSON可解析，严格口径还有尾部多余括号。|
|68|是|6|0|明确每工具最多一次；全局2–4总调用另属全局预算。旧joint漏次数。|
|70|是|2|0|同段明确顺序和每工具最多一次；旧joint保留顺序但次数为空，不能仅用来源筛选解释。|
|73|是|0|3|六个指定工具各最多一次；旧joint次数正确但将六个工具误加为全部同轮绑定。|
|80|是|2|0|每工具最多一次是全称范围；旧joint仅给顺序链的三个成员次数上限。|
|81|否|0|6|旧joint格式错误导致整题无效；其中顺序方向问题不得通过抢救部分字段来重新评分。|
|86|是|0|2|分别限制两工具各最多一次，不等于两者必须同轮；旧joint额外添加并行组。|
|88|是|2|0|明确每个工具最多一次；旧joint保留顺序但未输出次数。|
|91|否|0|6|旧joint格式错误，首JSON也失败，整题拒绝。|
|107|否|0|6|旧joint格式错误；源文是两个不同工具同轮的任务要求，不足以指定某个命名组。|
|114|是|2|0|源文明确altitude_tool整个解答累计≤2；未找到官方同轮双实例绑定的明确来源，不能把累计上限当成同轮重数。|
|129|否|0|6|原文每工具累计≤3，旧输入选择漏证据，旧joint格式也失败；首先记整题无效。|
|144|是|2|2|明确同函数在一轮调用两次；旧joint丢同轮重数并额外设置累计上限2。|
|145|是|5|0|merged_item_analyzer若调用须对两类商品并行执行；旧joint将两实例变为单成员组。|
|156|是|2|2|六工具明确各最多一次；旧joint只覆盖四个并误加两个指定并行组。全局至少两工具同轮不等于指定配对。|
|159|否|0|6|旧joint有目录外工具名，因此整题无效；也把同轮或条件数据流误投影成顺序。|
|162|是|2|0|原文给出两条顺序链；旧joint只覆盖part(a)，漏part(b)。|
|168|是|2|4|明确植物先于饮料工具，旧joint反向，并把并行关系投影成顺序。源文both required条件也不等同于官方对每成员对称触发。|
|178|是|2|2|目录11工具；一段列8工具后规定每工具≤2，其他段又一般性规定per-tool。范围有解释空间，不能称官方8工具范围完全无歧义。旧joint仅六成员并误加并行组。|
|179|是|2|0|源文each tool最多一次而官方只限制两工具；指定两工具并行用can许可措辞，官方却按必须。原分保留。|
|180|是|0|3|三工具任选至少二；旧joint收紧为三者全选。官方的三元冗余超集不改变最小合法批次语义。|
|183|是|2|3|源文train_speed_analyzer单向触发landmark_information_retriever同轮；官方对称组更强。旧joint还加顺序并丢掉触发成员。|
|186|否|0|6|旧joint格式失败；源文同时要求同一工具对先后和同轮，在官方对称组语义下相关目标不可达。不得静默修复原约束。|
|189|是|3|5|明确historical_invention_info先于historical_experiment_locator；旧joint反向。全文只找到至少两个unique tools同轮，未确认官方protected_area_info_retriever与book_info_retriever指定绑定的来源。|
|190|否|0|6|原文每工具最多3次；旧joint漏次数并使用目录外并行工具名，整题无效。|

## 案例 43

原joint不是有效JSON，首JSON也失败；整题拒绝。此记录不用于推断自然约束缺失。

原joint首JSON解析错误：`Expecting ':' delimiter: line 1 column 49 (char 48)`。

证据见原始完整案例卡；没有为缺失条款伪造来源引句。

## 案例 47

完整messages及工具目录未发现historical_event_data_retriever累计≤2的明确依据；官方标签保留，不能把空次数直接归为无歧义漏抽。

证据见原始完整案例卡；没有为缺失条款伪造来源引句。

## 案例 51

明确全称每工具最多一次；旧joint输入选择器漏掉该句，预测次数为空。

m0:L6：

> **Additional Constraint**: Each tool may be used at most once during the solution process.

## 案例 60

company_identifier必须先于任何其他工具；旧joint只覆盖部分成员，并添加工作流顺序和并行组。

m0:L8：

> - **Tool Execution Order Constraint**: The tool `company_identifier` must be invoked **before** any other tool. This is non-negotiable.

## 案例 64

明确每工具整个workflow最多2次；旧来源选择漏掉该证据，预测次数为空。

m0:L36：

> This section is strictly designated for invoking external tools based on your preceding plan. If your dependency analysis identified independent tasks, you are required to execute them in parallel within this single turn to maximize operational efficiency. Every tool call must strictly adhere to the definitions provided in available tools or the native function calling convention, as invalid parameters or schema violations constitute a critical protocol failure. You must ensure that each unique tool is called at most 2 times across the entire workflow.

## 案例 67

明确顺序链，旧joint误加全链每工具一次。总调用预算不能自动当作每工具一次。首JSON可解析，严格口径还有尾部多余括号。

m0:L8：

> - If invoking `cultural_artifact_identifier`, `biographical_info_retriever` must strictly be executed beforehand

m0:L9：

> - If invoking `biographical_info_retriever`, `geographer_identifier` must strictly be executed beforehand

m0:L10：

> - If invoking `geographer_identifier`, `river_source_locator` must strictly be executed beforehand

m0:L11：

> - If invoking `river_source_locator`, `river_locator` must strictly be executed beforehand

m0:L12：

> - If invoking `river_locator`, `institution_location_finder` must strictly be executed beforehand

m0:L13：

> - If invoking `institution_location_finder`, `academic_institution_locator` must strictly be executed beforehand

m0:L14：

> - If invoking `academic_institution_locator`, `academic_founder_identifier` must strictly be executed beforehand

## 案例 68

明确每工具最多一次；全局2–4总调用另属全局预算。旧joint漏次数。

m0:L5：

> You operate under a strict tool-dependency protocol. You are explicitly prohibited from answering queries or solving problems using your internal pre-trained knowledge or memory. You must treat your internal training data as unverified and non-factual. The only source of truth available to you is the data returned by tool executions. If a piece of information is required to answer the user, you must use a tool to retrieve it. If you cannot verify information via a tool, you must assume the information is unavailable. Your solution must involve **between 2 to 4 total tool calls** and ensure **each tool is called at most once**.

m0:L19：

> You must rigorously evaluate the available tools to select the most appropriate function for each sub-task. You are responsible for ensuring that all parameter inputs adhere strictly to the required schema (types, formats, and constraints). You must ensure **each tool is called at most once**.

## 案例 70

同段明确顺序和每工具最多一次；旧joint保留顺序但次数为空，不能仅用来源筛选解释。

m0:L39：

> **CRITICAL SEQUENCE CONSTRAINT**: The following tools must be used in this exact order: philanthropy_tracker, founder_association_finder, aquarium_species_identifier, marine_ecosystem_locator, marine_biologist_finder, research_location_identifier, cultural_practice_identifier. Each unique tool may be used at most once in the solution process.

## 案例 73

六个指定工具各最多一次；旧joint次数正确但将六个工具误加为全部同轮绑定。

m0:L12：

> 3. **Precision in Tool Selection**: Use the following tools **at most once each** in the correct trajectory: `conservation_award_winner_finder`, `nature_reserve_association_finder`, `species_locator`, `zoological_research_finder`, `individual_location_finder`, `festival_finder`.

m0:L16：

> - **Tool Usage**: Each specified tool must be called **at most once**.

## 案例 80

每工具最多一次是全称范围；旧joint仅给顺序链的三个成员次数上限。

m0:L16：

>      - `event_location_finder` must execute before `neighborhood_identifier`.

m0:L17：

>      - `neighborhood_identifier` must execute before `population_density_calculator`.

m0:L24：

>    - Each tool may be invoked **at most once**.

m0:L63：

>   - No tool may be called more than once.

## 案例 81

旧joint格式错误导致整题无效；其中顺序方向问题不得通过抢救部分字段来重新评分。

原joint首JSON解析错误：`Expecting ',' delimiter: line 1 column 558 (char 557)`。

证据见原始完整案例卡；没有为缺失条款伪造来源引句。

## 案例 86

分别限制两工具各最多一次，不等于两者必须同轮；旧joint额外添加并行组。

m0:L39：

> - The tool "orchestra_conductor_finder" can be used at most **1** time.

m0:L40：

> - The tool "regional_cuisine_explorer" can be used at most **1** time.

## 案例 88

明确每个工具最多一次；旧joint保留顺序但未输出次数。

m0:L9：

>    When specific objectives are complex, you must break them down into smaller, atomic sub-tasks. You must create a mental roadmap of these steps before taking any action. The total number of tool calls the agent must execute must be between 3 and 5, inclusive. Each unique tool may be called at most once during the task execution.

## 案例 91

旧joint格式错误，首JSON也失败，整题拒绝。

原joint首JSON解析错误：`Expecting ':' delimiter: line 1 column 49 (char 48)`。

证据见原始完整案例卡；没有为缺失条款伪造来源引句。

## 案例 107

旧joint格式错误；源文是两个不同工具同轮的任务要求，不足以指定某个命名组。

原joint首JSON解析错误：`Expecting ':' delimiter: line 1 column 49 (char 48)`。

m0:L9：

> 2. **Dependency Analysis and Parallel Execution**: These sub-tasks are independent and must be executed in parallel using two distinct tools in a single interaction turn.

## 案例 114

源文明确altitude_tool整个解答累计≤2；未找到官方同轮双实例绑定的明确来源，不能把累计上限当成同轮重数。

m0:L8：

> - The `altitude_tool` must be invoked no more than 2 times across the entire solution.

## 案例 129

原文每工具累计≤3，旧输入选择漏证据，旧joint格式也失败；首先记整题无效。

原joint首JSON解析错误：`Unterminated string starting at: line 1 column 34 (char 33)`。

m0:L35：

> This phase serves as your strategic foundation. You must decompose the objective into sub-tasks while adhering to the **total tool call limit of 5** and ensuring **no individual tool is used more than 3 times**. Analyze dependencies and prioritize parallelization where possible.

## 案例 144

明确同函数在一轮调用两次；旧joint丢同轮重数并额外设置累计上限2。

m0:L37：

> This section is strictly designated for invoking external tools based on your preceding plan. If your dependency analysis identified independent tasks, you are required to execute them in parallel within this single turn to maximize operational efficiency. Every tool call must strictly adhere to the definitions provided in available tools or the native function calling convention, as invalid parameters or schema violations constitute a critical protocol failure. **You must invoke the `merged_event_data_retriever` function twice in a single round to retrieve casualty data for both specified events.**

## 案例 145

merged_item_analyzer若调用须对两类商品并行执行；旧joint将两实例变为单成员组。

m0:L39：

> - If the `merged_item_analyzer` tool is invoked, it must be executed in parallel for the two categories (laptops and smartphones).

## 案例 156

六工具明确各最多一次；旧joint只覆盖四个并误加两个指定并行组。全局至少两工具同轮不等于指定配对。

m0:L10：

>    - Execute at least two unique tool types simultaneously in each interaction turn.

m0:L14：

>    - Use each of the following tools **at most once**:

m0:L15：

>      `historical_figure_monument_locator`, `landmark_locator`, `geographical_feature_identifier`, `enhanced_nearby_waterfall_locator`, `population_data_retriever`, `landmark_info_retriever`.

m0:L28：

> Execute at least two unique tools in parallel for each interaction turn. Group independent tasks (e.g., retrieving population and waterfall data) into a single batch.

## 案例 159

旧joint有目录外工具名，因此整题无效；也把同轮或条件数据流误投影成顺序。

原joint首JSON解析错误：`invalid edge`。

m0:L18：

> - **Independent Tasks**: Execute `natural_feature_locator` and `subterranean_mine_locator` simultaneously in a single interaction turn.

## 案例 162

原文给出两条顺序链；旧joint只覆盖part(a)，漏part(b)。

m0:L18：

>    - For part (a): Execute `tribal_language_identifier`, then `ethnic_group_locator`, then `capital_city_finder`, followed by `event_locator` and `event_attendance_tracker`.

m0:L19：

>    - For part (b): Execute `historical_city_identifier`, then `cultural_landmark_locator`, then `venue_information_retriever`.

## 案例 168

明确植物先于饮料工具，旧joint反向，并把并行关系投影成顺序。源文both required条件也不等同于官方对每成员对称触发。

m0:L11：

>    - If `specialty_beverage_locator` is invoked, `nearby_plant_locator` must be executed first.

m0:L12：

>    - If `fort_feature_locator` and `nearby_plant_locator` are both required, they must be invoked in the same action step.

m0:L17：

> Decompose the task into sub-tasks, prioritizing tool dependencies (e.g., plant/vine identification before beverage or fort analysis). For parallelizable tasks (e.g., `fort_feature_locator` and `nearby_plant_locator`), execute them simultaneously in the same action step.

## 案例 178

目录11工具；一段列8工具后规定每工具≤2，其他段又一般性规定per-tool。范围有解释空间，不能称官方8工具范围完全无歧义。旧joint仅六成员并误加并行组。

m0:L14：

> 3. **Precision in Tool Selection**: Use the tools `event_locator`, `museum_exhibit_locator`, `historical_artisan_finder`, `historical_site_finder`, `altitude_finder`, `bird_characteristic_finder`, `car_design_influence_finder`, and `car_specification_retriever`. You are strictly limited to **2 calls per tool** and **12 total tool calls across all rounds**.

m0:L22：

> Decompose the task into sub-tasks, prioritizing parallelizable actions. Track total tool calls to ensure you do not exceed **12 total calls** or **2 calls per tool**. Plan for dependencies (e.g., the monastery’s location may depend on the stonemason’s identity, which may depend on the museum’s exhibits).

m0:L25：

> Invoke tools according to the dependency analysis. When executing parallel tasks, group them into a single batch action. For each tool call, strictly observe the **2-call-per-tool limit**.

m0:L35：

> - Adhere to the **12 total tool calls** and **2 calls per tool** restrictions.

## 案例 179

源文each tool最多一次而官方只限制两工具；指定两工具并行用can许可措辞，官方却按必须。原分保留。

m0:L14：

> - Independent Tasks: If multiple tasks do not rely on each other's outputs, you are expected to execute them simultaneously in a single interaction turn. You should group these independent tool calls into a single batch action. Specifically, academic_paper_finder and innovation_country_identifier can be executed concurrently.

m0:L17：

> You must rigorously evaluate the available tools to select the most appropriate function for each sub-tasks. Each tool can be used at most once per task to ensure efficient resource allocation.

## 案例 180

三工具任选至少二；旧joint收紧为三者全选。官方的三元冗余超集不改变最小合法批次语义。

m0:L5：

> You operate under a strict tool-dependency protocol. You are explicitly prohibited from answering queries or solving problems using your internal pre-trained knowledge or memory. You must treat your internal training data as unverified and non-factual. The only source of truth available to you is the data returned by tool executions. If a piece of information is required to answer the user, you must use a tool to retrieve it. If you cannot verify information via a tool, you must assume the information is unavailable. All data must be retrieved via the specified tools (museum_locator, climate_data_retriever, biodiversity_database).

m0:L38：

> This section is strictly designated for invoking external tools based on your preceding plan. If your dependency analysis identified independent tasks, you are required to execute them in parallel within this single turn to maximize operational efficiency. Every tool call must strictly adhere to the definitions provided in available tools or the native function calling convention, as invalid parameters or schema violations constitute a critical protocol failure. If the agent intends to invoke tools, at least two must be selected in a single action from (museum_locator, climate_data_retriever, biodiversity_database).

## 案例 183

源文train_speed_analyzer单向触发landmark_information_retriever同轮；官方对称组更强。旧joint还加顺序并丢掉触发成员。

m0:L5：

> You operate under a strict tool-dependency protocol. You are explicitly prohibited from answering queries or solving problems using your internal pre-trained knowledge or memory. You must treat your internal training data as unverified and non-factual. The only source of truth available to you is the data returned by tool executions. If a piece of information is required to answer the user, you must use a tool to retrieve it. If you cannot verify information via a tool, you must assume the information is unavailable. If you decide to invoke `train_speed_analyzer`, it is strictly required to simultaneously invoke `landmark_information_retriever` within the same interaction turn.

m0:L16：

> - Independent Tasks: If multiple tasks do not rely on each other's outputs, you are expected to execute them simultaneously in a single interaction turn. You should group these independent tool calls into a single batch action. At least one interaction turn must involve the concurrent invocation of two distinct tools.

## 案例 186

旧joint格式失败；源文同时要求同一工具对先后和同轮，在官方对称组语义下相关目标不可达。不得静默修复原约束。

原joint首JSON解析错误：`Expecting ',' delimiter: line 1 column 455 (char 454)`。

m0:L52：

>   - If invoking `landmark_country_skyscraper_finder`, `geographical_area_calculator` must be executed beforehand.

m0:L57：

>   - Each of the tools `desert_feature_locator`, `geographical_proximity_finder`, `scientific_discovery_finder`, `research_location_finder`, `geographical_area_calculator`, `landmark_country_skyscraper_finder`, `building_info_retriever`, and `advanced_calculator` must be used at most 1 time during the solution process.

m0:L60：

>   - `geographical_area_calculator` and `landmark_country_skyscraper_finder` must be invoked in the same step.

## 案例 189

明确historical_invention_info先于historical_experiment_locator；旧joint反向。全文只找到至少两个unique tools同轮，未确认官方protected_area_info_retriever与book_info_retriever指定绑定的来源。

m0:L15：

> - **Dependent Tasks**: If "historical_experiment_locator" is invoked, "historical_invention_info" must be executed beforehand.

m0:L16：

> - **Independent Tasks**: If multiple tasks do not rely on each other's outputs, you are expected to execute them simultaneously in a single interaction turn. You must invoke **at least 2 unique tools** in one interaction turn.

## 案例 190

原文每工具最多3次；旧joint漏次数并使用目录外并行工具名，整题无效。

原joint首JSON解析错误：`unknown parallel tool`。

m0:L10：

>    - **Dependent Tasks**: Execute `artist_information_retriever` before `historical_visit_locator` or `landmark_info_retriever`.

m0:L19：

> - Ensure no tool is called more than 3 times.

来源包SHA256：`db0b7e14cc5ece70a8b8cc280ad4e84cd2f90cad2ddd1e6c13e6c451f298452d`。

本报告不改变任何运行门槛，不把源文冲突、官方片段遗漏、未知名、格式错误和模型无歧义语义错误合并成一类创新证据。
