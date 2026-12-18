Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing

[System.Windows.Forms.Application]::EnableVisualStyles()

$form = New-Object System.Windows.Forms.Form
$form.Text = "hello-pc Async UI Playground [0]"
$form.Size = New-Object System.Drawing.Size(780, 520)
$form.StartPosition = "Manual"
$form.Location = New-Object System.Drawing.Point(80, 80)
$form.TopMost = $true

# Left sidebar with 36 buttons so the UIA tree has ~55 realistic controls
$sidebar = New-Object System.Windows.Forms.FlowLayoutPanel
$sidebar.Location = New-Object System.Drawing.Point(10, 10)
$sidebar.Size = New-Object System.Drawing.Size(180, 460)
$sidebar.AutoScroll = $false
$navNames = @(
    "Overview","Orders","Tickets","Users","Inventory","Finance",
    "Channels","Inbox","Alerts","Audit","Export","Settings",
    "Tag A","Tag B","Tag C","Tag D","Tag E","Tag F",
    "Today","This Week","Pending","Errors","Urgent","Archived",
    "Group 1","Group 2","Group 3","Group 4","Group 5","Group 6",
    "State 1","State 2","State 3","State 4","State 5","State 6"
)
foreach ($nm in $navNames) {
    $b = New-Object System.Windows.Forms.Button
    $b.Text = $nm
    $b.Size = New-Object System.Drawing.Size(80, 22)
    $b.Margin = New-Object System.Windows.Forms.Padding(2)
    $sidebar.Controls.Add($b)
}
$form.Controls.Add($sidebar)

$txtSearch = New-Object System.Windows.Forms.TextBox
$txtSearch.Name = "SearchBox"
$txtSearch.AccessibleName = "SearchKeyword"
$txtSearch.Location = New-Object System.Drawing.Point(205, 16)
$txtSearch.Size = New-Object System.Drawing.Size(220, 26)
$txtSearch.Text = "Order"
$form.Controls.Add($txtSearch)

$btnSearch = New-Object System.Windows.Forms.Button
$btnSearch.Text = "Search"
$btnSearch.Location = New-Object System.Drawing.Point(435, 14)
$btnSearch.Size = New-Object System.Drawing.Size(75, 28)
$form.Controls.Add($btnSearch)

$btnSave = New-Object System.Windows.Forms.Button
$btnSave.Text = "Save"
$btnSave.Location = New-Object System.Drawing.Point(520, 14)
$btnSave.Size = New-Object System.Drawing.Size(75, 28)
$form.Controls.Add($btnSave)

$btnErr = New-Object System.Windows.Forms.Button
$btnErr.Text = "Error"
$btnErr.Location = New-Object System.Drawing.Point(605, 14)
$btnErr.Size = New-Object System.Drawing.Size(65, 28)
$form.Controls.Add($btnErr)

$btnHang = New-Object System.Windows.Forms.Button
$btnHang.Text = "Hang"
$btnHang.Location = New-Object System.Drawing.Point(680, 14)
$btnHang.Size = New-Object System.Drawing.Size(65, 28)
$form.Controls.Add($btnHang)

$btnReset = New-Object System.Windows.Forms.Button
$btnReset.Text = "Reset"
$btnReset.Location = New-Object System.Drawing.Point(680, 50)
$btnReset.Size = New-Object System.Drawing.Size(65, 24)
$form.Controls.Add($btnReset)

$lblStatus = New-Object System.Windows.Forms.Label
$lblStatus.Name = "StatusLabel"
$lblStatus.Text = "Ready"
$lblStatus.Location = New-Object System.Drawing.Point(205, 52)
$lblStatus.Size = New-Object System.Drawing.Size(260, 22)
$form.Controls.Add($lblStatus)

$lblTicker = New-Object System.Windows.Forms.Label
$lblTicker.Name = "NoiseTicker"
$lblTicker.Text = "Online: 42 | Tick #0"
$lblTicker.Location = New-Object System.Drawing.Point(475, 52)
$lblTicker.Size = New-Object System.Drawing.Size(200, 22)
$form.Controls.Add($lblTicker)

$lstResults = New-Object System.Windows.Forms.ListBox
$lstResults.Name = "ResultList"
$lstResults.AccessibleName = "ResultList"
$lstResults.Location = New-Object System.Drawing.Point(205, 85)
$lstResults.Size = New-Object System.Drawing.Size(250, 360)
$form.Controls.Add($lstResults)

$txtDetail = New-Object System.Windows.Forms.TextBox
$txtDetail.Name = "DetailBox"
$txtDetail.AccessibleName = "DetailPanel"
$txtDetail.Multiline = $true
$txtDetail.ReadOnly = $true
$txtDetail.Location = New-Object System.Drawing.Point(468, 85)
$txtDetail.Size = New-Object System.Drawing.Size(280, 360)
$txtDetail.Text = "No details yet"
$form.Controls.Add($txtDetail)

$script:saveCount = 0
$script:tickCount = 0

# Async 1200ms timers simulate real backend round-trips after an immediate intermediate spinner
$tSearch = New-Object System.Windows.Forms.Timer
$tSearch.Interval = 1200
$tSearch.Add_Tick({
    $tSearch.Stop()
    $kw = $txtSearch.Text
    if ([string]::IsNullOrWhiteSpace($kw)) { $kw = "Order" }
    $lstResults.Items.Clear()
    [void]$lstResults.Items.Add("${kw} #1001 - Paid")
    [void]$lstResults.Items.Add("${kw} #1002 - Pending")
    [void]$lstResults.Items.Add("${kw} #1003 - Shipping")
    [void]$lstResults.Items.Add("${kw} #1004 - Delivered")
    [void]$lstResults.Items.Add("${kw} #1005 - Refunding")
    $lblStatus.Text = "Search Done (5 items)"
})

$tDetail = New-Object System.Windows.Forms.Timer
$tDetail.Interval = 1200
$tDetail.Add_Tick({
    $tDetail.Stop()
    $sel = [string]$lstResults.SelectedItem
    if ([string]::IsNullOrWhiteSpace($sel)) { $sel = "Order #1001 - Paid" }
    $txtDetail.Text = "Detail Ready: $sel | Amount $198.00 | Reviewer: Alice"
    $lblStatus.Text = "Detail Loaded"
})

$tSave = New-Object System.Windows.Forms.Timer
$tSave.Interval = 1200
$tSave.Add_Tick({
    $tSave.Stop()
    $script:saveCount++
    $btnSave.Enabled = $true
    $lblStatus.Text = "Saved (#$($script:saveCount))"
})

# Background UI noise every 500ms
$tNoise = New-Object System.Windows.Forms.Timer
$tNoise.Interval = 500
$tNoise.Add_Tick({
    $script:tickCount++
    $lblTicker.Text = "Online: $(40 + ($script:tickCount % 7)) | Tick #$($script:tickCount)"
    if (($script:tickCount % 4) -eq 0) {
        $form.Text = "hello-pc Async UI Playground [$($script:tickCount)]"
    }
})
$tNoise.Start()

$btnSearch.Add_Click({
    $tSearch.Stop()
    $lstResults.Items.Clear()
    $lblStatus.Text = "Searching..."
    $sidebar.Controls[0].Focus() | Out-Null
    $tSearch.Start()
})

$lstResults.Add_SelectedIndexChanged({
    if ($lstResults.SelectedIndex -ge 0) {
        $tDetail.Stop()
        $txtDetail.Text = "Loading details..."
        $lblStatus.Text = "Loading details..."
        $tDetail.Start()
    }
})

$btnSave.Add_Click({
    $tSave.Stop()
    $btnSave.Enabled = $false
    $lblStatus.Text = "Saving..."
    $sidebar.Controls[1].Focus() | Out-Null
    $tSave.Start()
})

$btnErr.Add_Click({
    [System.Windows.Forms.MessageBox]::Show($form, "Save failed: permission check error (ERR_503)", "System Error", [System.Windows.Forms.MessageBoxButtons]::OK, [System.Windows.Forms.MessageBoxIcon]::Error) | Out-Null
})

$btnHang.Add_Click({
    $lblStatus.Text = "Simulating UI freeze..."
    [System.Windows.Forms.Application]::DoEvents()
    [System.Threading.Thread]::Sleep(1800)
    $lblStatus.Text = "Recovered"
})

$btnReset.Add_Click({
    $tSearch.Stop(); $tDetail.Stop(); $tSave.Stop()
    $lstResults.Items.Clear()
    $txtDetail.Text = "No details yet"
    $btnSave.Enabled = $true
    $lblStatus.Text = "Ready"
})

[void]$form.ShowDialog()
