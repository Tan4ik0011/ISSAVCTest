; ModuleID = '/app/eval/expression_study/results_upstream_simd_rev3/pointer_adapter/original/kernel.cpp'
source_filename = "/app/eval/expression_study/results_upstream_simd_rev3/pointer_adapter/original/kernel.cpp"
target datalayout = "e-m:e-p270:32:32-p271:32:32-p272:64:64-i64:64-f80:128-n8:16:32:64-S128"
target triple = "x86_64-pc-linux-gnu"

@a = dso_local local_unnamed_addr global float* null, align 8
@b = dso_local local_unnamed_addr global float* null, align 8
@c = dso_local local_unnamed_addr global float* null, align 8
@d = dso_local local_unnamed_addr global float* null, align 8
@e = dso_local local_unnamed_addr global float* null, align 8
@tsvc_observed_scalar = dso_local local_unnamed_addr global float 0.000000e+00, align 4

; Function Attrs: mustprogress nofree norecurse nosync nounwind uwtable
define dso_local noundef float @_Z4s319v() local_unnamed_addr #0 !dbg !9 {
  %1 = load float*, float** @c, align 8, !tbaa !13
  %2 = load float*, float** @d, align 8, !tbaa !13
  %3 = load float*, float** @a, align 8, !tbaa !13
  %4 = load float*, float** @e, align 8, !tbaa !13
  %5 = load float*, float** @b, align 8, !tbaa !13
  br label %7, !dbg !17

6:                                                ; preds = %7
  store float %36, float* @tsvc_observed_scalar, align 4, !dbg !18, !tbaa !19
  ret float %36, !dbg !21

7:                                                ; preds = %7, %0
  %8 = phi i64 [ 0, %0 ], [ %37, %7 ]
  %9 = phi float [ 0.000000e+00, %0 ], [ %36, %7 ]
  %10 = getelementptr inbounds float, float* %1, i64 %8, !dbg !22
  %11 = load float, float* %10, align 4, !dbg !22, !tbaa !19
  %12 = getelementptr inbounds float, float* %2, i64 %8, !dbg !23
  %13 = load float, float* %12, align 4, !dbg !23, !tbaa !19
  %14 = fadd float %11, %13, !dbg !24
  %15 = getelementptr inbounds float, float* %3, i64 %8, !dbg !25
  store float %14, float* %15, align 4, !dbg !26, !tbaa !19
  %16 = fadd float %9, %14, !dbg !27
  %17 = load float, float* %10, align 4, !dbg !28, !tbaa !19
  %18 = getelementptr inbounds float, float* %4, i64 %8, !dbg !29
  %19 = load float, float* %18, align 4, !dbg !29, !tbaa !19
  %20 = fadd float %17, %19, !dbg !30
  %21 = getelementptr inbounds float, float* %5, i64 %8, !dbg !31
  store float %20, float* %21, align 4, !dbg !32, !tbaa !19
  %22 = fadd float %16, %20, !dbg !33
  %23 = or i64 %8, 1, !dbg !34
  %24 = getelementptr inbounds float, float* %1, i64 %23, !dbg !22
  %25 = load float, float* %24, align 4, !dbg !22, !tbaa !19
  %26 = getelementptr inbounds float, float* %2, i64 %23, !dbg !23
  %27 = load float, float* %26, align 4, !dbg !23, !tbaa !19
  %28 = fadd float %25, %27, !dbg !24
  %29 = getelementptr inbounds float, float* %3, i64 %23, !dbg !25
  store float %28, float* %29, align 4, !dbg !26, !tbaa !19
  %30 = fadd float %22, %28, !dbg !27
  %31 = load float, float* %24, align 4, !dbg !28, !tbaa !19
  %32 = getelementptr inbounds float, float* %4, i64 %23, !dbg !29
  %33 = load float, float* %32, align 4, !dbg !29, !tbaa !19
  %34 = fadd float %31, %33, !dbg !30
  %35 = getelementptr inbounds float, float* %5, i64 %23, !dbg !31
  store float %34, float* %35, align 4, !dbg !32, !tbaa !19
  %36 = fadd float %30, %34, !dbg !33
  %37 = add nuw nsw i64 %8, 2, !dbg !34
  %38 = icmp eq i64 %37, 32000, !dbg !35
  br i1 %38, label %6, label %7, !dbg !17, !llvm.loop !36
}

attributes #0 = { mustprogress nofree norecurse nosync nounwind uwtable "frame-pointer"="none" "min-legal-vector-width"="0" "no-trapping-math"="true" "stack-protector-buffer-size"="8" "target-cpu"="x86-64" "target-features"="+avx,+avx2,+crc32,+cx8,+fxsr,+mmx,+popcnt,+sse,+sse2,+sse3,+sse4.1,+sse4.2,+ssse3,+x87,+xsave" "tune-cpu"="generic" }

!llvm.dbg.cu = !{!0}
!llvm.module.flags = !{!2, !3, !4, !5, !6, !7}
!llvm.ident = !{!8}

!0 = distinct !DICompileUnit(language: DW_LANG_C_plus_plus_14, file: !1, producer: "Debian clang version 14.0.6", isOptimized: true, runtimeVersion: 0, emissionKind: LineTablesOnly, splitDebugInlining: false, nameTableKind: None)
!1 = !DIFile(filename: "/app/eval/expression_study/results_upstream_simd_rev3/pointer_adapter/original/kernel.cpp", directory: "/app/eval/expression_study/results_upstream_simd_rev3/pointer_adapter/original", checksumkind: CSK_MD5, checksum: "cf262de79dc7fad624769d7ae9123856")
!2 = !{i32 7, !"Dwarf Version", i32 5}
!3 = !{i32 2, !"Debug Info Version", i32 3}
!4 = !{i32 1, !"wchar_size", i32 4}
!5 = !{i32 7, !"PIC Level", i32 2}
!6 = !{i32 7, !"PIE Level", i32 2}
!7 = !{i32 7, !"uwtable", i32 1}
!8 = !{!"Debian clang version 14.0.6"}
!9 = distinct !DISubprogram(name: "s319", scope: !10, file: !10, line: 6, type: !11, scopeLine: 6, flags: DIFlagPrototyped | DIFlagAllCallsDescribed, spFlags: DISPFlagDefinition | DISPFlagOptimized, unit: !0, retainedNodes: !12)
!10 = !DIFile(filename: "kernel.cpp", directory: "/app/eval/expression_study/results_upstream_simd_rev3/pointer_adapter/original", checksumkind: CSK_MD5, checksum: "cf262de79dc7fad624769d7ae9123856")
!11 = !DISubroutineType(types: !12)
!12 = !{}
!13 = !{!14, !14, i64 0}
!14 = !{!"any pointer", !15, i64 0}
!15 = !{!"omnipotent char", !16, i64 0}
!16 = !{!"Simple C++ TBAA"}
!17 = !DILocation(line: 9, column: 1, scope: !9)
!18 = !DILocation(line: 15, column: 26, scope: !9)
!19 = !{!20, !20, i64 0}
!20 = !{!"float", !15, i64 0}
!21 = !DILocation(line: 16, column: 5, scope: !9)
!22 = !DILocation(line: 10, column: 20, scope: !9)
!23 = !DILocation(line: 10, column: 27, scope: !9)
!24 = !DILocation(line: 10, column: 25, scope: !9)
!25 = !DILocation(line: 10, column: 13, scope: !9)
!26 = !DILocation(line: 10, column: 18, scope: !9)
!27 = !DILocation(line: 11, column: 17, scope: !9)
!28 = !DILocation(line: 12, column: 20, scope: !9)
!29 = !DILocation(line: 12, column: 27, scope: !9)
!30 = !DILocation(line: 12, column: 25, scope: !9)
!31 = !DILocation(line: 12, column: 13, scope: !9)
!32 = !DILocation(line: 12, column: 18, scope: !9)
!33 = !DILocation(line: 13, column: 17, scope: !9)
!34 = !DILocation(line: 9, column: 30, scope: !9)
!35 = !DILocation(line: 9, column: 19, scope: !9)
!36 = distinct !{!36, !17, !37, !38}
!37 = !DILocation(line: 14, column: 9, scope: !9)
!38 = !{!"llvm.loop.mustprogress"}
