#pragma once

#include "Desktop.h"
#include <QJsonArray>
#include <QJsonObject>
#include <QMap>
#include <QRegularExpression>
#include <algorithm>

namespace st {

inline void refineScreenshotTerms(const QImage& image, const QList<Block>& blocks,
    const QStringList& request, QJsonObject& result)
{
    const auto source = result.value("sourceLanguage").toString().section('-', 0, 0);
    const auto target = result.value("targetLanguage").toString().section('-', 0, 0);
    auto segments = result.value("segments").toArray();
    if (source != "en" || target != "zh" || blocks.size() != request.size() ||
        blocks.size() != segments.size()) return;

    static const QRegularExpression threshold(R"(^over\s+(\d+(?:[.,]\d+)?)\s*ms$)");
    struct Header {
        QRect scenario;
        QRect duration;
        QRect frames;
        QRect timing;
    };
    struct Candidate {
        int index;
        QRect cell;
        QString translation;
    };
    QMap<QPair<int, int>, Header> headers;
    QList<Candidate> candidates;
    QList<int> commentRows;
    QStringList labels;
    for (int i = 0; i < blocks.size(); ++i) {
        const auto label = blocks[i].text.simplified().toLower();
        labels << label;
        if (label != request[i].simplified().toLower()) continue;
        if (label == "opening comments" || label == "scrolling comments") {
            commentRows << i;
            continue;
        }
        const auto timing = threshold.match(label);
        if (!timing.hasMatch() && label != "scenario" && label != "duration" &&
            label != "frames" && label != "main thread busy") continue;
        const auto cell = screenshotTableCellBounds(image, blocks[i]);
        if (cell.isEmpty()) continue;
        auto& header = headers[{cell.top(), cell.bottom()}];
        QString translation;
        if (label == "scenario") {
            header.scenario = cell;
            translation = "场景";
        } else if (label == "duration") {
            header.duration = cell;
            translation = "耗时";
        } else if (label == "frames") {
            header.frames = cell;
            translation = "帧数";
        } else if (timing.hasMatch()) {
            if (header.timing.isEmpty() || cell.left() < header.timing.left()) header.timing = cell;
            translation = "超过 " + timing.captured(1).replace(',', '.') + " ms";
        } else {
            translation = "主线程占用";
        }
        candidates << Candidate{i, cell, translation};
    }

    bool changed = false;
    auto setTranslation = [&](int i, const QString& text) {
        if (segments[i].toString().isEmpty() || segments[i].toString() == text) return;
        segments.replace(i, text);
        changed = true;
    };
    for (const auto& header : headers) {
        // Four ordered cells on the same pair of rules identify a timing table.
        if (header.scenario.isEmpty() || header.duration.isEmpty() || header.frames.isEmpty() ||
            header.timing.isEmpty() || header.scenario.right() >= header.duration.left() ||
            header.duration.right() >= header.frames.left() || header.frames.right() >= header.timing.left()) continue;
        for (const auto& entry : candidates) {
            if (entry.cell.top() == header.scenario.top() && entry.cell.bottom() == header.scenario.bottom() &&
                entry.cell.left() >= header.scenario.left()) setTranslation(entry.index, entry.translation);
        }
        if (commentRows.isEmpty()) continue;

        // Follow connected cells down the scenario column and stop at a gap.
        QList<QPair<QRect, int>> rows;
        for (int i = 0; i < blocks.size(); ++i) {
            if (blocks[i].box.top() <= header.scenario.bottom() ||
                blocks[i].box.left() < header.scenario.left() ||
                blocks[i].box.right() > header.scenario.right()) continue;
            const auto cell = screenshotTableCellBounds(image, blocks[i]);
            if (!cell.isEmpty() && cell.left() == header.scenario.left() && cell.right() == header.scenario.right())
                rows.append({cell, i});
        }
        std::sort(rows.begin(), rows.end(), [](const auto& a, const auto& b){ return a.first.top() < b.first.top(); });
        auto preceding = header.scenario;
        for (const auto& [cell, index] : rows) {
            if (cell != preceding && (cell.top() <= preceding.bottom() || cell.top() > preceding.bottom() + 6)) break;
            preceding = cell;
            if (commentRows.contains(index))
                setTranslation(index, labels[index] == "opening comments" ? "打开评论" : "滚动评论");
        }
    }
    if (!changed) return;
    QStringList text;
    for (const auto& segment : segments) text << segment.toString();
    result["segments"] = segments;
    result["translated"] = text.join('\n');
}

}
