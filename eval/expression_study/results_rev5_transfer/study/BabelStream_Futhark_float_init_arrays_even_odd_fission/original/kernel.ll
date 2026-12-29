; ModuleID = '/workspace/eval/expression_study/results_rev5_transfer/study/BabelStream_Futhark_float_init_arrays_even_odd_fission/original/kernel.cpp'
source_filename = "/workspace/eval/expression_study/results_rev5_transfer/study/BabelStream_Futhark_float_init_arrays_even_odd_fission/original/kernel.cpp"
target datalayout = "e-m:e-p270:32:32-p271:32:32-p272:64:64-i64:64-f80:128-n8:16:32:64-S128"
target triple = "x86_64-pc-linux-gnu"

; Function Attrs: mustprogress nofree norecurse nosync nounwind uwtable writeonly
define dso_local void @_Z6kerneliPfS_S_fff(i32 noundef %0, float* nocapture noundef writeonly %1, float* nocapture noundef writeonly %2, float* nocapture noundef writeonly %3, float noundef %4, float noundef %5, float noundef %6) local_unnamed_addr #0 !dbg !9 {
  %8 = icmp sgt i32 %0, 0, !dbg !13
  br i1 %8, label %9, label %159, !dbg !14

9:                                                ; preds = %7
  %10 = zext i32 %0 to i64, !dbg !13
  %11 = icmp ult i32 %0, 32, !dbg !14
  br i1 %11, label %145, label %12, !dbg !14

12:                                               ; preds = %9
  %13 = getelementptr float, float* %1, i64 %10, !dbg !14
  %14 = getelementptr float, float* %2, i64 %10, !dbg !14
  %15 = getelementptr float, float* %3, i64 %10, !dbg !14
  %16 = icmp ugt float* %14, %1, !dbg !14
  %17 = icmp ugt float* %13, %2, !dbg !14
  %18 = and i1 %16, %17, !dbg !14
  %19 = icmp ugt float* %15, %1, !dbg !14
  %20 = icmp ugt float* %13, %3, !dbg !14
  %21 = and i1 %19, %20, !dbg !14
  %22 = or i1 %18, %21, !dbg !14
  %23 = icmp ugt float* %15, %2, !dbg !14
  %24 = icmp ugt float* %14, %3, !dbg !14
  %25 = and i1 %23, %24, !dbg !14
  %26 = or i1 %22, %25, !dbg !14
  br i1 %26, label %145, label %27, !dbg !14

27:                                               ; preds = %12
  %28 = and i64 %10, 4294967264, !dbg !14
  %29 = insertelement <8 x float> poison, float %4, i64 0, !dbg !14
  %30 = shufflevector <8 x float> %29, <8 x float> poison, <8 x i32> zeroinitializer, !dbg !14
  %31 = insertelement <8 x float> poison, float %4, i64 0, !dbg !14
  %32 = shufflevector <8 x float> %31, <8 x float> poison, <8 x i32> zeroinitializer, !dbg !14
  %33 = insertelement <8 x float> poison, float %4, i64 0, !dbg !14
  %34 = shufflevector <8 x float> %33, <8 x float> poison, <8 x i32> zeroinitializer, !dbg !14
  %35 = insertelement <8 x float> poison, float %4, i64 0, !dbg !14
  %36 = shufflevector <8 x float> %35, <8 x float> poison, <8 x i32> zeroinitializer, !dbg !14
  %37 = insertelement <8 x float> poison, float %5, i64 0, !dbg !14
  %38 = shufflevector <8 x float> %37, <8 x float> poison, <8 x i32> zeroinitializer, !dbg !14
  %39 = insertelement <8 x float> poison, float %5, i64 0, !dbg !14
  %40 = shufflevector <8 x float> %39, <8 x float> poison, <8 x i32> zeroinitializer, !dbg !14
  %41 = insertelement <8 x float> poison, float %5, i64 0, !dbg !14
  %42 = shufflevector <8 x float> %41, <8 x float> poison, <8 x i32> zeroinitializer, !dbg !14
  %43 = insertelement <8 x float> poison, float %5, i64 0, !dbg !14
  %44 = shufflevector <8 x float> %43, <8 x float> poison, <8 x i32> zeroinitializer, !dbg !14
  %45 = insertelement <8 x float> poison, float %6, i64 0, !dbg !14
  %46 = shufflevector <8 x float> %45, <8 x float> poison, <8 x i32> zeroinitializer, !dbg !14
  %47 = insertelement <8 x float> poison, float %6, i64 0, !dbg !14
  %48 = shufflevector <8 x float> %47, <8 x float> poison, <8 x i32> zeroinitializer, !dbg !14
  %49 = insertelement <8 x float> poison, float %6, i64 0, !dbg !14
  %50 = shufflevector <8 x float> %49, <8 x float> poison, <8 x i32> zeroinitializer, !dbg !14
  %51 = insertelement <8 x float> poison, float %6, i64 0, !dbg !14
  %52 = shufflevector <8 x float> %51, <8 x float> poison, <8 x i32> zeroinitializer, !dbg !14
  %53 = add nsw i64 %28, -32, !dbg !14
  %54 = lshr exact i64 %53, 5, !dbg !14
  %55 = add nuw nsw i64 %54, 1, !dbg !14
  %56 = and i64 %55, 1, !dbg !14
  %57 = icmp eq i64 %53, 0, !dbg !14
  br i1 %57, label %115, label %58, !dbg !14

58:                                               ; preds = %27
  %59 = and i64 %55, 1152921504606846974, !dbg !14
  br label %60, !dbg !14

60:                                               ; preds = %60, %58
  %61 = phi i64 [ 0, %58 ], [ %112, %60 ], !dbg !15
  %62 = phi i64 [ 0, %58 ], [ %113, %60 ]
  %63 = getelementptr inbounds float, float* %1, i64 %61, !dbg !15
  %64 = bitcast float* %63 to <8 x float>*, !dbg !16
  store <8 x float> %30, <8 x float>* %64, align 4, !dbg !16, !tbaa !17, !alias.scope !21, !noalias !24
  %65 = getelementptr inbounds float, float* %63, i64 8, !dbg !16
  %66 = bitcast float* %65 to <8 x float>*, !dbg !16
  store <8 x float> %32, <8 x float>* %66, align 4, !dbg !16, !tbaa !17, !alias.scope !21, !noalias !24
  %67 = getelementptr inbounds float, float* %63, i64 16, !dbg !16
  %68 = bitcast float* %67 to <8 x float>*, !dbg !16
  store <8 x float> %34, <8 x float>* %68, align 4, !dbg !16, !tbaa !17, !alias.scope !21, !noalias !24
  %69 = getelementptr inbounds float, float* %63, i64 24, !dbg !16
  %70 = bitcast float* %69 to <8 x float>*, !dbg !16
  store <8 x float> %36, <8 x float>* %70, align 4, !dbg !16, !tbaa !17, !alias.scope !21, !noalias !24
  %71 = getelementptr inbounds float, float* %2, i64 %61, !dbg !15
  %72 = bitcast float* %71 to <8 x float>*, !dbg !27
  store <8 x float> %38, <8 x float>* %72, align 4, !dbg !27, !tbaa !17, !alias.scope !28, !noalias !29
  %73 = getelementptr inbounds float, float* %71, i64 8, !dbg !27
  %74 = bitcast float* %73 to <8 x float>*, !dbg !27
  store <8 x float> %40, <8 x float>* %74, align 4, !dbg !27, !tbaa !17, !alias.scope !28, !noalias !29
  %75 = getelementptr inbounds float, float* %71, i64 16, !dbg !27
  %76 = bitcast float* %75 to <8 x float>*, !dbg !27
  store <8 x float> %42, <8 x float>* %76, align 4, !dbg !27, !tbaa !17, !alias.scope !28, !noalias !29
  %77 = getelementptr inbounds float, float* %71, i64 24, !dbg !27
  %78 = bitcast float* %77 to <8 x float>*, !dbg !27
  store <8 x float> %44, <8 x float>* %78, align 4, !dbg !27, !tbaa !17, !alias.scope !28, !noalias !29
  %79 = getelementptr inbounds float, float* %3, i64 %61, !dbg !15
  %80 = bitcast float* %79 to <8 x float>*, !dbg !30
  store <8 x float> %46, <8 x float>* %80, align 4, !dbg !30, !tbaa !17, !alias.scope !29
  %81 = getelementptr inbounds float, float* %79, i64 8, !dbg !30
  %82 = bitcast float* %81 to <8 x float>*, !dbg !30
  store <8 x float> %48, <8 x float>* %82, align 4, !dbg !30, !tbaa !17, !alias.scope !29
  %83 = getelementptr inbounds float, float* %79, i64 16, !dbg !30
  %84 = bitcast float* %83 to <8 x float>*, !dbg !30
  store <8 x float> %50, <8 x float>* %84, align 4, !dbg !30, !tbaa !17, !alias.scope !29
  %85 = getelementptr inbounds float, float* %79, i64 24, !dbg !30
  %86 = bitcast float* %85 to <8 x float>*, !dbg !30
  store <8 x float> %52, <8 x float>* %86, align 4, !dbg !30, !tbaa !17, !alias.scope !29
  %87 = or i64 %61, 32, !dbg !15
  %88 = getelementptr inbounds float, float* %1, i64 %87, !dbg !15
  %89 = bitcast float* %88 to <8 x float>*, !dbg !16
  store <8 x float> %30, <8 x float>* %89, align 4, !dbg !16, !tbaa !17, !alias.scope !21, !noalias !24
  %90 = getelementptr inbounds float, float* %88, i64 8, !dbg !16
  %91 = bitcast float* %90 to <8 x float>*, !dbg !16
  store <8 x float> %32, <8 x float>* %91, align 4, !dbg !16, !tbaa !17, !alias.scope !21, !noalias !24
  %92 = getelementptr inbounds float, float* %88, i64 16, !dbg !16
  %93 = bitcast float* %92 to <8 x float>*, !dbg !16
  store <8 x float> %34, <8 x float>* %93, align 4, !dbg !16, !tbaa !17, !alias.scope !21, !noalias !24
  %94 = getelementptr inbounds float, float* %88, i64 24, !dbg !16
  %95 = bitcast float* %94 to <8 x float>*, !dbg !16
  store <8 x float> %36, <8 x float>* %95, align 4, !dbg !16, !tbaa !17, !alias.scope !21, !noalias !24
  %96 = getelementptr inbounds float, float* %2, i64 %87, !dbg !15
  %97 = bitcast float* %96 to <8 x float>*, !dbg !27
  store <8 x float> %38, <8 x float>* %97, align 4, !dbg !27, !tbaa !17, !alias.scope !28, !noalias !29
  %98 = getelementptr inbounds float, float* %96, i64 8, !dbg !27
  %99 = bitcast float* %98 to <8 x float>*, !dbg !27
  store <8 x float> %40, <8 x float>* %99, align 4, !dbg !27, !tbaa !17, !alias.scope !28, !noalias !29
  %100 = getelementptr inbounds float, float* %96, i64 16, !dbg !27
  %101 = bitcast float* %100 to <8 x float>*, !dbg !27
  store <8 x float> %42, <8 x float>* %101, align 4, !dbg !27, !tbaa !17, !alias.scope !28, !noalias !29
  %102 = getelementptr inbounds float, float* %96, i64 24, !dbg !27
  %103 = bitcast float* %102 to <8 x float>*, !dbg !27
  store <8 x float> %44, <8 x float>* %103, align 4, !dbg !27, !tbaa !17, !alias.scope !28, !noalias !29
  %104 = getelementptr inbounds float, float* %3, i64 %87, !dbg !15
  %105 = bitcast float* %104 to <8 x float>*, !dbg !30
  store <8 x float> %46, <8 x float>* %105, align 4, !dbg !30, !tbaa !17, !alias.scope !29
  %106 = getelementptr inbounds float, float* %104, i64 8, !dbg !30
  %107 = bitcast float* %106 to <8 x float>*, !dbg !30
  store <8 x float> %48, <8 x float>* %107, align 4, !dbg !30, !tbaa !17, !alias.scope !29
  %108 = getelementptr inbounds float, float* %104, i64 16, !dbg !30
  %109 = bitcast float* %108 to <8 x float>*, !dbg !30
  store <8 x float> %50, <8 x float>* %109, align 4, !dbg !30, !tbaa !17, !alias.scope !29
  %110 = getelementptr inbounds float, float* %104, i64 24, !dbg !30
  %111 = bitcast float* %110 to <8 x float>*, !dbg !30
  store <8 x float> %52, <8 x float>* %111, align 4, !dbg !30, !tbaa !17, !alias.scope !29
  %112 = add nuw i64 %61, 64, !dbg !15
  %113 = add i64 %62, 2, !dbg !15
  %114 = icmp eq i64 %113, %59, !dbg !15
  br i1 %114, label %115, label %60, !dbg !15, !llvm.loop !31

115:                                              ; preds = %60, %27
  %116 = phi i64 [ 0, %27 ], [ %112, %60 ]
  %117 = icmp eq i64 %56, 0, !dbg !15
  br i1 %117, label %143, label %118, !dbg !15

118:                                              ; preds = %115
  %119 = getelementptr inbounds float, float* %1, i64 %116, !dbg !15
  %120 = bitcast float* %119 to <8 x float>*, !dbg !16
  store <8 x float> %30, <8 x float>* %120, align 4, !dbg !16, !tbaa !17, !alias.scope !21, !noalias !24
  %121 = getelementptr inbounds float, float* %119, i64 8, !dbg !16
  %122 = bitcast float* %121 to <8 x float>*, !dbg !16
  store <8 x float> %32, <8 x float>* %122, align 4, !dbg !16, !tbaa !17, !alias.scope !21, !noalias !24
  %123 = getelementptr inbounds float, float* %119, i64 16, !dbg !16
  %124 = bitcast float* %123 to <8 x float>*, !dbg !16
  store <8 x float> %34, <8 x float>* %124, align 4, !dbg !16, !tbaa !17, !alias.scope !21, !noalias !24
  %125 = getelementptr inbounds float, float* %119, i64 24, !dbg !16
  %126 = bitcast float* %125 to <8 x float>*, !dbg !16
  store <8 x float> %36, <8 x float>* %126, align 4, !dbg !16, !tbaa !17, !alias.scope !21, !noalias !24
  %127 = getelementptr inbounds float, float* %2, i64 %116, !dbg !15
  %128 = bitcast float* %127 to <8 x float>*, !dbg !27
  store <8 x float> %38, <8 x float>* %128, align 4, !dbg !27, !tbaa !17, !alias.scope !28, !noalias !29
  %129 = getelementptr inbounds float, float* %127, i64 8, !dbg !27
  %130 = bitcast float* %129 to <8 x float>*, !dbg !27
  store <8 x float> %40, <8 x float>* %130, align 4, !dbg !27, !tbaa !17, !alias.scope !28, !noalias !29
  %131 = getelementptr inbounds float, float* %127, i64 16, !dbg !27
  %132 = bitcast float* %131 to <8 x float>*, !dbg !27
  store <8 x float> %42, <8 x float>* %132, align 4, !dbg !27, !tbaa !17, !alias.scope !28, !noalias !29
  %133 = getelementptr inbounds float, float* %127, i64 24, !dbg !27
  %134 = bitcast float* %133 to <8 x float>*, !dbg !27
  store <8 x float> %44, <8 x float>* %134, align 4, !dbg !27, !tbaa !17, !alias.scope !28, !noalias !29
  %135 = getelementptr inbounds float, float* %3, i64 %116, !dbg !15
  %136 = bitcast float* %135 to <8 x float>*, !dbg !30
  store <8 x float> %46, <8 x float>* %136, align 4, !dbg !30, !tbaa !17, !alias.scope !29
  %137 = getelementptr inbounds float, float* %135, i64 8, !dbg !30
  %138 = bitcast float* %137 to <8 x float>*, !dbg !30
  store <8 x float> %48, <8 x float>* %138, align 4, !dbg !30, !tbaa !17, !alias.scope !29
  %139 = getelementptr inbounds float, float* %135, i64 16, !dbg !30
  %140 = bitcast float* %139 to <8 x float>*, !dbg !30
  store <8 x float> %50, <8 x float>* %140, align 4, !dbg !30, !tbaa !17, !alias.scope !29
  %141 = getelementptr inbounds float, float* %135, i64 24, !dbg !30
  %142 = bitcast float* %141 to <8 x float>*, !dbg !30
  store <8 x float> %52, <8 x float>* %142, align 4, !dbg !30, !tbaa !17, !alias.scope !29
  br label %143, !dbg !14

143:                                              ; preds = %115, %118
  %144 = icmp eq i64 %28, %10, !dbg !14
  br i1 %144, label %159, label %145, !dbg !14

145:                                              ; preds = %12, %9, %143
  %146 = phi i64 [ 0, %12 ], [ 0, %9 ], [ %28, %143 ]
  %147 = xor i64 %146, -1, !dbg !14
  %148 = and i64 %10, 1, !dbg !14
  %149 = icmp eq i64 %148, 0, !dbg !14
  br i1 %149, label %155, label %150, !dbg !14

150:                                              ; preds = %145
  %151 = getelementptr inbounds float, float* %1, i64 %146, !dbg !35
  store float %4, float* %151, align 4, !dbg !16, !tbaa !17
  %152 = getelementptr inbounds float, float* %2, i64 %146, !dbg !36
  store float %5, float* %152, align 4, !dbg !27, !tbaa !17
  %153 = getelementptr inbounds float, float* %3, i64 %146, !dbg !37
  store float %6, float* %153, align 4, !dbg !30, !tbaa !17
  %154 = or i64 %146, 1, !dbg !15
  br label %155, !dbg !14

155:                                              ; preds = %150, %145
  %156 = phi i64 [ %146, %145 ], [ %154, %150 ]
  %157 = sub nsw i64 0, %10, !dbg !14
  %158 = icmp eq i64 %147, %157, !dbg !14
  br i1 %158, label %159, label %160, !dbg !14

159:                                              ; preds = %155, %160, %143, %7
  ret void, !dbg !38

160:                                              ; preds = %155, %160
  %161 = phi i64 [ %169, %160 ], [ %156, %155 ]
  %162 = getelementptr inbounds float, float* %1, i64 %161, !dbg !35
  store float %4, float* %162, align 4, !dbg !16, !tbaa !17
  %163 = getelementptr inbounds float, float* %2, i64 %161, !dbg !36
  store float %5, float* %163, align 4, !dbg !27, !tbaa !17
  %164 = getelementptr inbounds float, float* %3, i64 %161, !dbg !37
  store float %6, float* %164, align 4, !dbg !30, !tbaa !17
  %165 = add nuw nsw i64 %161, 1, !dbg !15
  %166 = getelementptr inbounds float, float* %1, i64 %165, !dbg !35
  store float %4, float* %166, align 4, !dbg !16, !tbaa !17
  %167 = getelementptr inbounds float, float* %2, i64 %165, !dbg !36
  store float %5, float* %167, align 4, !dbg !27, !tbaa !17
  %168 = getelementptr inbounds float, float* %3, i64 %165, !dbg !37
  store float %6, float* %168, align 4, !dbg !30, !tbaa !17
  %169 = add nuw nsw i64 %161, 2, !dbg !15
  %170 = icmp eq i64 %169, %10, !dbg !13
  br i1 %170, label %159, label %160, !dbg !14, !llvm.loop !39
}

attributes #0 = { mustprogress nofree norecurse nosync nounwind uwtable writeonly "frame-pointer"="none" "min-legal-vector-width"="0" "no-trapping-math"="true" "stack-protector-buffer-size"="8" "target-cpu"="x86-64" "target-features"="+avx,+avx2,+crc32,+cx8,+fxsr,+mmx,+popcnt,+sse,+sse2,+sse3,+sse4.1,+sse4.2,+ssse3,+x87,+xsave" "tune-cpu"="generic" }

!llvm.dbg.cu = !{!0}
!llvm.module.flags = !{!2, !3, !4, !5, !6, !7}
!llvm.ident = !{!8}

!0 = distinct !DICompileUnit(language: DW_LANG_C_plus_plus_14, file: !1, producer: "Debian clang version 14.0.6", isOptimized: true, runtimeVersion: 0, emissionKind: LineTablesOnly, splitDebugInlining: false, nameTableKind: None)
!1 = !DIFile(filename: "/workspace/eval/expression_study/results_rev5_transfer/study/BabelStream_Futhark_float_init_arrays_even_odd_fission/original/kernel.cpp", directory: "/workspace/eval/expression_study/results_rev5_transfer/study/BabelStream_Futhark_float_init_arrays_even_odd_fission/original", checksumkind: CSK_MD5, checksum: "07e66e846745fef6a1619ed6b1804463")
!2 = !{i32 7, !"Dwarf Version", i32 5}
!3 = !{i32 2, !"Debug Info Version", i32 3}
!4 = !{i32 1, !"wchar_size", i32 4}
!5 = !{i32 7, !"PIC Level", i32 2}
!6 = !{i32 7, !"PIE Level", i32 2}
!7 = !{i32 7, !"uwtable", i32 1}
!8 = !{!"Debian clang version 14.0.6"}
!9 = distinct !DISubprogram(name: "kernel", scope: !10, file: !10, line: 1, type: !11, scopeLine: 1, flags: DIFlagPrototyped | DIFlagAllCallsDescribed, spFlags: DISPFlagDefinition | DISPFlagOptimized, unit: !0, retainedNodes: !12)
!10 = !DIFile(filename: "kernel.cpp", directory: "/workspace/eval/expression_study/results_rev5_transfer/study/BabelStream_Futhark_float_init_arrays_even_odd_fission/original", checksumkind: CSK_MD5, checksum: "07e66e846745fef6a1619ed6b1804463")
!11 = !DISubroutineType(types: !12)
!12 = !{}
!13 = !DILocation(line: 2, column: 19, scope: !9)
!14 = !DILocation(line: 2, column: 1, scope: !9)
!15 = !DILocation(line: 2, column: 34, scope: !9)
!16 = !DILocation(line: 3, column: 10, scope: !9)
!17 = !{!18, !18, i64 0}
!18 = !{!"float", !19, i64 0}
!19 = !{!"omnipotent char", !20, i64 0}
!20 = !{!"Simple C++ TBAA"}
!21 = !{!22}
!22 = distinct !{!22, !23}
!23 = distinct !{!23, !"LVerDomain"}
!24 = !{!25, !26}
!25 = distinct !{!25, !23}
!26 = distinct !{!26, !23}
!27 = !DILocation(line: 4, column: 10, scope: !9)
!28 = !{!25}
!29 = !{!26}
!30 = !DILocation(line: 5, column: 10, scope: !9)
!31 = distinct !{!31, !14, !32, !33, !34}
!32 = !DILocation(line: 6, column: 3, scope: !9)
!33 = !{!"llvm.loop.mustprogress"}
!34 = !{!"llvm.loop.isvectorized", i32 1}
!35 = !DILocation(line: 3, column: 5, scope: !9)
!36 = !DILocation(line: 4, column: 5, scope: !9)
!37 = !DILocation(line: 5, column: 5, scope: !9)
!38 = !DILocation(line: 7, column: 1, scope: !9)
!39 = distinct !{!39, !14, !32, !33, !34}
