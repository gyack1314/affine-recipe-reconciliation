# 试验配方的物料权限与不确定回执

同一试验台按配方做分样、测量和交接。动作声明列出模拟设备可能回报的状态。

动作回执中的轮次取自 episodes 文件的 run 字段，foreign_ok 元组最后的字段给出回执自己的轮次。设备操作号只在本轮内唯一。体积单位为 mL。

## 本地资料

资料目录为 inputs。文本均采用 UTF-8。源文件保留研究组的记法，JSON 文件提供设备能力、演练数据或操作记录，具体文件可用资料清点命令查询。

## 本机运行

兼容 Python 3.11，仅使用标准库。清点工具检查资料完整性并列出来源文件。

```sh
python3 inventory.py inputs
python3 -m unittest discover -s tests -v
```
