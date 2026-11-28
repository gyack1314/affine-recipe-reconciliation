# 多相机坐标配方的区域编译与反查

扫描片使用合成栅格。配置中的矩阵是局部仿射数据，坐标范围左闭右开。所有单位、像素原点和误差与所声明坐标空间绑定。

稀疏栅格三元组表示整数像素下标与测量值，未列点为缺测。views 中的两种请求各自声明容差与可接受的预览条件。declarations 中的替换声明各自叠加在原始空间目录上。

## 本地资料

资料目录为 inputs。文本均采用 UTF-8。源文件保留研究组的记法，JSON 文件提供设备能力、演练数据或操作记录，具体文件可用资料清点命令查询。

## 本机运行

兼容 Python 3.11，仅使用标准库。清点工具检查资料完整性并列出来源文件。

```sh
python3 inventory.py inputs
python3 -m unittest discover -s tests -v
```

## coordrec：坐标配方编译器

`coordrec` 包把声明文件编译成可执行的坐标配方，供定位与反查使用。新片（扫描栅格 JSON）与新坐标规则（.coords 声明）可直接接入。

### 坐标约定

- 坐标区域一律左闭右开：`[x0,x1) × [y0,y1)`。
- 像素下标 `(i, j)`：i 沿第一轴（列）、j 沿第二轴（行），从 0 起。
- `origin corner`：像素 `(i,j)` 覆盖 `[i,i+1)×[j,j+1)`，代表点 `(i+0.5, j+0.5)`。
- `origin center`：像素 `(i,j)` 覆盖 `[i-0.5,i+0.5)×[j-0.5,j+0.5)`，代表点 `(i, j)`。
- `origin mark`：非像素空间（装夹、视图），无像素下标换算。
- `axes` 声明坐标架方向；轴间翻转由仿射矩阵表达，像素下标与坐标只按 origin 约定换算。
- 每条变换的 `error` 是该变换输出侧（目标空间单位）的局部误差上界；组合误差沿路径按线性部分谱范数传播累加。

### 声明语法（.coords）

```
space <id> axes(<±x|±y>,<±x|±y>) unit <单位> origin <corner|center|mark>
    bounds [x0,x1) x [y0,y1)
transform <id>: <src> -> <dst> [where x in [a,b) [and y in [c,d)]]
    affine [a,b,tx;c,d,ty] error <上界>
override <id> for <src> -> <dst> [where ...] affine [...] error <上界>
map <id> from <src1,src2,...> to <dst>
```

语句可跨行（续行以空白开头），`#` 之后为注释。`override` 按区域替换已声明变换的分区，被替换声明的来源保留在分区记录中。

### 编译期核对

- 变换与地图引用的空间必须已声明；分区区域裁剪到空间边界，**绝不扩大有效区**。
- 同一地图同一源空间存在多条路径时，按源空间重叠区域**整段比对**：组合矩阵恒等才判定“可互换”；否则报告分歧区域与最大偏差（偏差度量用角点极值，等价认定绝不依赖角点数值接近）。
- 相邻分区共用一条边时核对整条共享边：位置相容记为连续缝；不相容记为冲突缝，按左闭右开约定归属，**不生成平均点**。
- 重复坐标（目标空间多重覆盖）、无逆或仅有局部逆的区域都在编译报告中列出来源。

### 可调用入口（Python API）

```python
import coordrec as cr

# 编译与加载新配方（版次不可变，已发表的图始终可按当时对应关系查询）
catalog = cr.compile_recipe(["declarations/mosaic.coords"],
                            scans="scans.json", edition="published")
cr.load_recipe(catalog, ["declarations/mosaic.coords",
                         "declarations/revised.coords"], edition="recalibrated")

# 逐点查询 / 反查（观察台点击）
cr.query_point(catalog, "published", "mosaic", (11, 4),
               use="registration", tolerance=0.05)
cr.reverse_lookup(catalog, "flattened", "mosaic", (12, 4))
cr.forward_map(catalog, "published", "mosaic", "right", pixel=(6, 5))

# 批量生成叠图（工作站整片栅格）
views = cr.load_views("views.json")
cr.render_overlay(catalog, "recalibrated", "mosaic", views["requests"][1])

# 版次影响评估与跨版次点击检查
cr.assess_impact(catalog, "published", "recalibrated", "mosaic", tolerance=0.05)
cr.inspect_point(catalog, ["published", "recalibrated"], "mosaic", (12, 4))

# 编译报告：路径、整段比对、接缝、覆盖重叠、诊断
cr.compile_report(catalog, "published")
```

### 查询结果要点

- `status`：`formal`（可用于正式套准）/ `preview`（仅供预览）/ `blank`（空白标记，目标超出资料覆盖）。
- `admissible`：是否可作为正式套准的唯一证据。路径不一致或一个正向目标对应多处原像素时一律为 `false`。
- `hint`：预览用途且允许歧义时为 `"dashed"`（虚线提示，可继续显示）。
- `candidates`：全部候选来源——原片、原像素或原像素范围（无逆时）、路径、声明来源（文件与行号）、组合误差上界、逆的状态（`unique` / `local` / `none`）。
- 缺测像素：`value` 为 `null`，`value_status` 为 `missing`。

### 叠图执行约定

- 像元 `(i, j)` 以其左下角点（左闭约定的归属点）采样，判定函数与逐点查询相同；测试逐像元核对批量结果与逐点查询一致。
- 分块（tile）只是执行方式：整块落在同一组路径的精确有效区内且不跨冲突缝时走快速通道，否则逐像元完整查询。粗分块不会盖掉内部不连续边，也不会扩大任何一条变换的有效区。
- 无覆盖像元标记为空白（`status="blank"`）。

### 命令行

```sh
python3 -m coordrec report  --views inputs/views.json --edition recalibrated
python3 -m coordrec query   --views inputs/views.json --scans inputs/scans.json \
    --edition published --map mosaic --point 12 4 --tolerance 0.05
python3 -m coordrec forward --views inputs/views.json --scans inputs/scans.json \
    --edition published --map mosaic --source right --pixel 6 5
python3 -m coordrec overlay --views inputs/views.json --scans inputs/scans.json \
    --edition published --map mosaic --request measure
python3 -m coordrec impact  --views inputs/views.json --scans inputs/scans.json \
    --base published --new recalibrated --map mosaic --tolerance 0.05
python3 -m coordrec inspect --views inputs/views.json --scans inputs/scans.json \
    --editions published recalibrated --map mosaic --point 12 4
```

也可直接用 `--declarations a.coords b.coords ...` 编译临时版次（名为 `cli`）。所有输出为 JSON（UTF-8）。

### 限制

- 区域级报告（路径有效区、影响评估的区域划分）对轴对齐线性部分（对角或交换）是精确的；一般仿射下逐点查询与反查仍然精确，区域报告会标注为近似并退化为保守超集。
- 链中间出现无逆变换时，反查保留来源但不再继续回推（结果中标注）。
- 区域记录用于报告与调度；边界线本身的归属一律以逐点查询（左闭右开）为准。
